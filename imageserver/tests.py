"""
Tests for the images served to signed-in staff. Run them in a deployed project: python manage.py test imageserver
CollectionSpace is never called: the tests replace the request to it.
"""

import configparser
import io
from os import path
from unittest import mock

from django.contrib.auth.models import AnonymousUser, User
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import include
from django.urls import path as url_path

from common import appconfig
from cspace_django_site import settings
from imageserver import views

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
