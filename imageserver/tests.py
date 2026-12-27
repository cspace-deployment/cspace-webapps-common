"""
Tests for the images served to signed-in staff. Run them in a deployed project: python manage.py test imageserver
CollectionSpace is never called: the tests replace the request to it.
"""

import configparser
import io
import os
import tempfile
from os import path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import AnonymousUser, User
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import include
from django.urls import path as url_path

from common import appconfig
from cspace_django_site import settings
from imageserver import serena, views

urlpatterns = [url_path('staffimages/', include('imageserver.staff_urls'))]

CSID = '5dbc3c43-b765-4c10-9d5d'
THUMBNAIL = 'blobs/%s/derivatives/Thumbnail/content' % CSID
PICTURE = b'the museum picture'
IMAGES = path.join(settings.BASE_DIR, 'client_modules/static_assets')


class FakeAnswer(io.BytesIO):
    def info(self):
        return {'Content-Type': 'image/jpeg', 'Content-Disposition': 'inline; filename="a.jpg"'}


@override_settings(ROOT_URLCONF='imageserver.tests')
@mock.patch.object(settings, 'STATIC_ROOT', IMAGES)
@mock.patch.object(views, 'staff_links', None)
@mock.patch.object(views, 'staff_links_broken', False)
class StaffImages(TestCase):

    def setUp(self):
        patcher = mock.patch('imageserver.views.urllib.request.urlopen', side_effect=lambda url: FakeAnswer(PICTURE))
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user('staff')
        self.client = Client()

    def sign_in(self):
        self.client.force_login(self.user, backend='django.contrib.auth.backends.ModelBackend')

    def get(self, image=THUMBNAIL):
        return self.client.get('/staffimages/' + image)

    def assertRefused(self, response):
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response['Content-Type'].startswith('image/'))
        self.assertNotIn(PICTURE, response.content)
        self.assertGreater(len(response.content), 0)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.urlopen.assert_not_called()

    def test_signed_in(self):
        self.sign_in()
        for image in THUMBNAIL, 'blobs/%s/derivatives/OriginalJpeg/content' % CSID, 'blobs/%s/content' % CSID:
            with self.subTest(image=image):
                response = self.get(image)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, PICTURE)
                self.assertEqual(response['Content-Type'], 'image/jpeg')
                self.assertTrue(self.urlopen.call_args[0][0].endswith('/cspace-services/' + image))

    def test_signed_in_headers(self):
        self.sign_in()
        response = self.get()
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(response['X-Frame-Options'], 'SAMEORIGIN')
        self.assertNotIn('Access-Control-Allow-Origin', response)

    def test_signed_out(self):
        self.assertRefused(self.get())

    def test_after_signing_out(self):
        self.sign_in()
        self.client.logout()
        self.assertRefused(self.get())

    def test_made_up_session(self):
        self.client.cookies['sessionid'] = 'made-up'
        self.assertRefused(self.get())

    def test_expired_session(self):
        self.sign_in()
        session = self.client.session
        session.set_expiry(-1)
        session.save()
        self.assertRefused(self.get())

    def test_error_in_the_sign_in_check(self):
        class BrokenRequest:
            @property
            def user(self):
                raise RuntimeError('the session store is down')

        self.assertRefused(views.get_staff_image(BrokenRequest(), THUMBNAIL))

    def test_no_user_on_the_request(self):
        self.assertRefused(views.get_staff_image(RequestFactory().get('/'), THUMBNAIL))

    def test_only_a_true_answer_lets_a_request_through(self):
        request = RequestFactory().get('/')
        request.user = mock.Mock()  # its is_authenticated is a Mock, which counts as true in an if
        self.assertRefused(views.get_staff_image(request, THUMBNAIL))

    def test_only_blobs(self):
        self.sign_in()
        for image in ('media/%s' % CSID, 'blobs/%s' % CSID, 'blobs', THUMBNAIL + '/more', 'x/' + THUMBNAIL,
                      'blobs/../media/content', THUMBNAIL + '%3Fa=b'):
            with self.subTest(image=image):
                self.assertRefused(self.get(image))
        # Django's own 404: a line break never reaches the view
        self.assertEqual(self.get(THUMBNAIL + '%0A').status_code, 404)
        self.urlopen.assert_not_called()

    def test_refused_even_without_the_picture(self):
        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        with mock.patch.object(views, 'imageunavailable', 'no-such-file.svg'):
            response = views.get_staff_image(request, THUMBNAIL)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.content, b'')

    def test_collectionspace_error(self):
        self.sign_in()
        self.urlopen.side_effect = OSError('no answer')
        with mock.patch.object(views, 'imageunavailable', '404.svg'):
            response = self.get()
        self.assertNotIn(PICTURE, response.content)
        self.assertEqual(response['Cache-Control'], 'private, no-store')


# made up for these tests
SERENA = {'server': 'https://serena.example.edu', 'museum': 'pahma', 'key_id': 'test-1',
          'key': 'example-signing-key-not-a-secret-0', 'person_key': 'example-person-key-not-a-secret-00'}


@override_settings(ROOT_URLCONF='imageserver.tests')
@mock.patch.object(settings, 'STATIC_ROOT', IMAGES)
@mock.patch.object(views, 'staff_links_broken', False)
@mock.patch.object(views, 'staff_links', serena.StaffLinks(**SERENA))
class StaffImagesFromSerena(TestCase):

    def setUp(self):
        patcher = mock.patch('imageserver.views.urllib.request.urlopen')
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user('staff@example.edu')

    def tearDown(self):
        self.urlopen.assert_not_called()  # CollectionSpace is never asked

    def sign_in(self):
        self.client.force_login(self.user, backend='django.contrib.auth.backends.ModelBackend')

    def get(self, image=THUMBNAIL):
        return self.client.get('/staffimages/' + image)

    def assertRefused(self, response):
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('Location', response)
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_signed_in(self):
        self.sign_in()
        for image in THUMBNAIL, 'blobs/%s/derivatives/OriginalJpeg/content' % CSID, 'blobs/%s/content' % CSID:
            with self.subTest(image=image), mock.patch('imageserver.serena.time.time', return_value=1000.9):
                response = self.get(image)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response['Cache-Control'], 'private, no-store')
                link = urlsplit(response['Location'])
                self.assertEqual('%s://%s%s' % link[:3], 'https://serena.example.edu/pahma/staffimages/' + image)
                query = parse_qs(link.query)
                person = serena.sign(SERENA['person_key'], 'staff@example.edu')
                self.assertEqual(query, {
                    'exp': ['1060'], 'uid': [person], 'kid': ['test-1'],
                    'sig': [serena.sign(SERENA['key'], 'v2\nstaff\npahma\n%s\n1060\n%s' % (image, person))]})

    def test_signed_out(self):
        self.assertRefused(self.get())
        self.sign_in()
        self.client.logout()
        self.assertRefused(self.get())

    def test_only_blobs(self):
        self.sign_in()
        for image in 'media/%s' % CSID, 'blobs/%s' % CSID, THUMBNAIL + '/more', 'x/' + THUMBNAIL, 'blobs/../content':
            with self.subTest(image=image):
                self.assertRefused(self.get(image))

    def test_the_links_own_parameters_are_ours(self):
        self.sign_in()
        location = self.client.get('/staffimages/%s?uid=someone-else&exp=9' % THUMBNAIL)['Location']
        self.assertNotIn('someone-else', location)
        self.assertEqual(location.count('uid='), 1)

    def test_error_while_signing(self):
        self.sign_in()
        with mock.patch.object(serena.StaffLinks, 'link', side_effect=RuntimeError('staff@example.edu')), \
                mock.patch.object(views, 'loginfo') as log:
            self.assertRefused(self.get())
        self.assertNotIn('staff@example.edu', str(log.call_args_list))

    def test_the_log_has_no_link_or_person(self):
        self.sign_in()
        with mock.patch.object(views, 'loginfo') as log:
            query = parse_qs(urlsplit(self.get()['Location']).query)
        written = str(log.call_args_list)
        self.assertIn(THUMBNAIL, written)
        for secret in query['sig'][0], query['uid'][0], 'staff@example.edu', SERENA['key'], SERENA['person_key']:
            self.assertNotIn(secret, written)

    def test_settings_that_cannot_be_used_refuse_everyone(self):
        self.sign_in()
        with mock.patch.object(views, 'staff_links', None), mock.patch.object(views, 'staff_links_broken', True):
            self.assertRefused(self.get())


class SerenaLinks(SimpleTestCase):

    def test_the_example_in_serenas_design_document(self):
        text = '\n'.join(('v2', 'staff', 'pahma', 'blobs/0a1b2c3d-1111-2222-3333-444455556666/derivatives/Medium/content',
                          '1791590400', 'ZXhhbXBsZS1jb2RlLW5vdC1hLXJlYWwtcGVyc29uLTA'))
        self.assertEqual(serena.sign('example-key-not-a-secret', text), '0frrTSzwlyjSYGu0VgH5LwfMrRTO5_17-Mx9fbqi2pQ')

    def test_person_code(self):
        links = serena.StaffLinks(**SERENA)
        code = links.person_code('staff@example.edu')
        self.assertRegex(code, r'^[A-Za-z0-9_-]{43}$')
        self.assertEqual(code, links.person_code('staff@example.edu'))
        self.assertNotEqual(code, links.person_code('other@example.edu'))
        other_key = serena.StaffLinks(**{**SERENA, 'person_key': 'another-person-key-not-a-secret-00'})
        self.assertNotEqual(code, other_key.person_code('staff@example.edu'))
        for nobody in '', None:
            with self.assertRaises(ValueError):
                links.person_code(nobody)


class SerenaSettings(SimpleTestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def write(self, text):
        with open(path.join(self.directory, 'staffimages.cfg'), 'w') as f:
            f.write(text)

    def load(self, **changes):
        self.write('[serena]\n' + ''.join('%s = %s\n' % item for item in {**SERENA, **changes}.items()))
        return serena.load(self.directory)

    def assertBad(self, expected, *hidden):
        with self.assertRaises(serena.BadSettings) as caught:
            serena.load(self.directory)
        self.assertIn(expected, str(caught.exception))
        for value in hidden:
            self.assertNotIn(value, str(caught.exception))

    def test_no_file(self):
        self.assertIsNone(serena.load(self.directory))

    def test_every_setting(self):
        self.assertEqual(vars(self.load()), SERENA)
        base64_key = 'ab+/cd%s0123456789abcdef0123456789abcdefg='
        self.assertEqual(self.load(key=base64_key).key, base64_key)
        self.assertEqual(self.load(server='http://localhost:8300').server, 'http://localhost:8300')

    def test_not_valid(self):
        for name, value in (('server', ''), ('server', 'http://serena.example.edu'), ('server', SERENA['server'] + '/'),
                            ('museum', 'PAHMA'), ('museum', 'pahma/x'), ('key_id', 'a b'), ('key', 'too-short-key'),
                            ('key', ''), ('person_key', 'too-short-key'), ('person_key', '')):
            with self.subTest(name=name, value=value):
                with self.assertRaises(serena.BadSettings):
                    self.load(**{name: value})
                self.assertBad(': ' + name, *([value] if value else []))

    def test_the_two_keys_must_differ(self):
        with self.assertRaises(serena.BadSettings):
            self.load(person_key=SERENA['key'])
        self.assertBad('must be different', SERENA['key'])

    def test_a_file_that_cannot_be_read(self):
        self.write('')
        self.assertBad('missing or not valid')
        self.write('key = %s\n' % SERENA['key'])
        self.assertBad('could not be read', SERENA['key'])
        os.remove(path.join(self.directory, 'staffimages.cfg'))
        os.symlink(path.join(self.directory, 'gone'), path.join(self.directory, 'staffimages.cfg'))
        self.assertBad('could not be read')


class StaffImageserverSetting(SimpleTestCase):

    def load(self, staff_line):
        with open(path.join(settings.BASE_DIR, 'config', 'common.cfg')) as f:
            lines = [line for line in f if not line.startswith('STAFF_IMAGESERVER')]
        config = configparser.RawConfigParser()
        config.read_string(''.join(lines).replace('[search]\n', '[search]\n' + staff_line, 1))
        with mock.patch('common.appconfig.cspace.getConfig', return_value=config):
            return appconfig.loadConfiguration('common')

    def test_set(self):
        prmz = self.load('STAFF_IMAGESERVER = /pahma/staffimages\n')
        self.assertEqual(prmz.STAFF_IMAGESERVER, '/pahma/staffimages')
        self.assertNotEqual(prmz.IMAGESERVER, prmz.STAFF_IMAGESERVER)

    def test_missing_or_empty(self):
        for line in '', 'STAFF_IMAGESERVER =\n':
            with self.subTest(line=line):
                prmz = self.load(line)
                self.assertEqual(prmz.STAFF_IMAGESERVER, prmz.IMAGESERVER)
