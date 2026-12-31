"""
Tests for handing map files to Berkeley Mapper through S3. Run them in a deployed project: python manage.py test common
AWS and Solr are never called, and the places are made up.
"""

import csv
import io
import subprocess
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.test import SimpleTestCase

from common import mapfiles, utils

LINK = ('https://a-bucket.s3.us-west-2.amazonaws.com/bmapper/museum/x.csv?X-Amz-Algorithm=AWS4-HMAC-SHA256'
        '&X-Amz-Credential=AKIDEXAMPLE%2F20270101%2Fus-west-2%2Fs3%2Faws4_request&X-Amz-Expires=900'
        '&X-Amz-Security-Token=made%2Bup%2F%2Ftoken%3D%3D&X-Amz-Signature=0123abcd')
FIELDS = [{'name': name, 'solrfield': name + '_s', 'label': name, 'fieldtype': 'string'} for name in ('musno', 'name')]


def settings(**changes):
    values = dict(FIELDS={'bMapper': FIELDS}, BMAPPERSERVER='https://webapps.example.edu', BMAPPERDIR='bmapper/museum',
                  BMAPPERCONFIGFILE='museum.xml', BMAPPERBUCKET='a-bucket',
                  BMAPPERURL='https://mapper.example.edu/index.html?ViewResults=tab&tabfile=%s&configfile=%s&maptype=Terrain')
    values.update(changes)
    return SimpleNamespace(**values)


def record(number, location='10.5,-20.25'):
    item = {'csid': 'csid-%s' % number,
            'otherfields': [{'name': 'musno', 'value': 'T-%s' % number}, {'name': 'name', 'value': ['caf\u00e9', 'cup']},
                            {'name': 'secret', 'value': 'not a map field'}]}
    if location is not None:
        item['location'] = location
    return item


def answer(returncode=0, stdout=b'', stderr=b''):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class BerkeleyMapper(SimpleTestCase):

    def setUp(self):
        self.aws = self.patch('common.mapfiles.subprocess.run', side_effect=[answer(), answer(stdout=LINK.encode() + b'\n')])
        # the map must never be written to the server's disk
        self.open = self.patch('builtins.open', side_effect=AssertionError('a file was opened'))

    def patch(self, target, **options):
        patcher = mock.patch(target, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def make_map(self, items, request, **changes):
        def search(context, prmz, request):
            context.update(items=items, count=len(items))
            return context

        with mock.patch('common.utils.doSearch', side_effect=search):
            return utils.setupBMapper(None, request, {}, settings(**changes))

    def rows(self):
        contents = self.aws.call_args_list[0][1]['input'].decode()
        return list(csv.reader(io.StringIO(contents, newline=''), delimiter='\t'))

    def test_select_all(self):
        self.make_map([record(n) for n in range(50)], {'select-items': 'on'})
        self.assertEqual(len(self.rows()), 50)
        self.assertEqual(self.rows()[0], ['T-0', 'caf&#233;|cup', '10.5', '-20.25'])

    def test_three_ticked_out_of_fifty(self):
        self.make_map([record(n) for n in range(50)], {'item-%s' % n: 'csid-%s' % n for n in (3, 7, 49)})
        self.assertEqual([row[0] for row in self.rows()], ['T-3', 'T-7', 'T-49'])

    def test_records_without_a_location_are_left_out(self):
        context = self.make_map([record(1), record(2, None), record(3, '')], {'select-items': 'on'})
        self.assertEqual([row[0] for row in self.rows()], ['T-1'])
        self.assertIn('1 points of the 3 selected', context['mapmsg'][0])

    def test_line_endings_are_unchanged(self):
        self.make_map([record(1)], {'select-items': 'on'})
        self.assertTrue(self.aws.call_args_list[0][1]['input'].endswith(b'-20.25\r\n'))

    def test_the_whole_link_survives_inside_the_address(self):
        context = self.make_map([record(1)], {'select-items': 'on'})
        query = parse_qs(urlsplit(context['bmapperurl']).query)
        self.assertEqual(query, {'ViewResults': ['tab'], 'tabfile': [LINK], 'maptype': ['Terrain'],
                                 'configfile': ['https://webapps.example.edu/bmapper/museum/museum.xml']})

    def test_no_bucket(self):
        with self.assertRaisesMessage(mapfiles.MapFileError, 'BMAPPERBUCKET is not set'):
            self.make_map([record(1)], {'select-items': 'on'}, BMAPPERBUCKET='')
        self.aws.assert_not_called()


class Share(SimpleTestCase):

    def share(self, *answers):
        with mock.patch('common.mapfiles.subprocess.run', side_effect=answers) as self.aws:
            return mapfiles.share('T-1\t10.5\t-20.25\r\n', 'a-bucket', 'bmapper/museum')

    def test_upload_and_sign(self):
        self.assertEqual(self.share(answer(), answer(stdout=LINK.encode() + b'\n')), LINK)
        upload, sign = [call[0][0] for call in self.aws.call_args_list]
        address = upload[4]
        self.assertRegex(address, r'^s3://a-bucket/bmapper/museum/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\.csv$')
        self.assertEqual(sign[1:6], ['s3', 'presign', address, '--expires-in', '900'])

    def test_each_file_has_its_own_name(self):
        names = set()
        for _ in range(5):
            self.share(answer(), answer(stdout=LINK.encode()))
            names.add(self.aws.call_args_list[0][0][0][4])
        self.assertEqual(len(names), 5)

    def test_refused(self):
        refusal = answer(1, stderr=b'upload failed: An error occurred (AccessDenied) when calling PutObject: arn:aws:x')
        with self.assertRaises(mapfiles.MapFileError) as caught:
            self.share(refusal)
        self.assertEqual(str(caught.exception), 'aws s3 cp failed: AccessDenied')
        self.assertEqual(self.aws.call_count, 1)

    def test_no_usable_link(self):
        with self.assertRaises(mapfiles.MapFileError):
            self.share(answer(), answer(stdout=b''))

    def test_errors_never_hold_the_link_or_the_contents(self):
        timeout = subprocess.TimeoutExpired(['aws'], 60, output=LINK.encode())
        for problem in timeout, FileNotFoundError(2, 'No such file or directory'), answer(255, LINK.encode(), LINK.encode()):
            with self.subTest(problem=type(problem).__name__):
                with self.assertRaises(mapfiles.MapFileError) as caught:
                    self.share(answer(), problem)
                self.assertNotIn('Signature', str(caught.exception))
                self.assertNotIn('10.5', str(caught.exception))
                # a traceback in the log would show an original error that isn't hidden
                hidden = caught.exception.__suppress_context__ or caught.exception.__context__ is None
                self.assertTrue(hidden)
