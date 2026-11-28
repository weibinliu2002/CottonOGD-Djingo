"""批 6 测试：v1 auth / files（统一信封 + 分层服务）。"""
from __future__ import annotations

import os
import re
import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from CottonOGD.models import FileRecord
from CottonOGD.tests.helpers import assert_error, assert_ok

V1 = '/CottonOGD_api/api/v1'
PASSWORD = 'Str0ngPass1'
TMP_STORAGE = tempfile.mkdtemp(prefix='v1-files-')


def _jwt(user):
    from rest_framework_simplejwt.tokens import RefreshToken

    return str(RefreshToken.for_user(user).access_token)


def _last_key(email):
    from django.core import mail

    for item in reversed(mail.outbox):
        if email not in item.to:
            continue
        match = re.search(r'/confirm-email/([A-Za-z0-9]+)/', item.body)
        if match:
            return match.group(1)
    return None


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    CACHES={'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'v1-auth-files-test',
    }},
)
class AuthV1Tests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def _register(self, email='a@example.com', username='alice'):
        return self.client.post(f'{V1}/auth/register/', {
            'email': email, 'username': username,
            'password': PASSWORD, 'confirm_password': PASSWORD,
        }, format='json')

    def _register_verified(self, email='a@example.com', username='alice'):
        resp = self._register(email, username)
        assert resp.status_code == 200, resp.content
        key = _last_key(email)
        self.assertIsNotNone(key)
        assert_ok(self.client.post(f'{V1}/auth/verify-email/',
                                   {'key': key}, format='json'))

    def test_register_success_envelope(self):
        data = assert_ok(self._register())
        self.assertEqual(data['email'], 'a@example.com')
        self.assertFalse(data['email_verified'])
        self.assertEqual(data['user']['username'], 'alice')
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.get(email='a@example.com')
        self.assertFalse(user.is_active)
        from django.core import mail

        self.assertTrue(any('a@example.com' in item.to for item in mail.outbox))

    def test_register_missing_param(self):
        assert_error(self.client.post(f'{V1}/auth/register/',
                                      {'email': 'x@example.com'},
                                      format='json'), code=40001)

    def test_register_weak_password(self):
        assert_error(self.client.post(f'{V1}/auth/register/', {
            'email': 'x@example.com', 'username': 'x',
            'password': 'password', 'confirm_password': 'password',
        }, format='json'), code=40002)

    def test_login_requires_verification_then_ok(self):
        self._register()
        assert_error(self.client.post(f'{V1}/auth/login/', {
            'email': 'a@example.com', 'password': PASSWORD},
            format='json'), code=40301)

        key = _last_key('a@example.com')
        assert_ok(self.client.post(f'{V1}/auth/verify-email/',
                                   {'key': key}, format='json'))
        data = assert_ok(self.client.post(f'{V1}/auth/login/', {
            'email': 'a@example.com', 'password': PASSWORD}, format='json'))
        self.assertTrue(data['access'])
        self.assertTrue(data['refresh'])
        self.assertTrue(data['user']['email_verified'])

    def test_login_bad_credentials(self):
        assert_error(self.client.post(f'{V1}/auth/login/', {
            'username': 'nobody', 'password': 'WrongPass1'}, format='json'),
            code=40101)

    def test_refresh_invalid(self):
        assert_error(self.client.post(f'{V1}/auth/refresh/',
                                      {'refresh': 'bad'}, format='json'),
                     code=40101)

    def test_me_requires_auth_and_returns_user(self):
        assert_error(self.client.get(f'{V1}/auth/me/'), code=40101)
        self._register_verified()
        login = assert_ok(self.client.post(f'{V1}/auth/login/', {
            'email': 'a@example.com', 'password': PASSWORD}, format='json'))
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer ' + login['access'])
        data = assert_ok(self.client.get(f'{V1}/auth/me/'))
        self.assertEqual(data['username'], 'alice')
        self.assertEqual(data['bound_third_party_accounts'], [])

    def test_session_create_and_delete(self):
        data = assert_ok(self.client.post(f'{V1}/auth/session/'))
        self.assertTrue(data['uuid'])
        self.assertTrue(data['token'])
        self.assertEqual(self.client.cookies['auth_token'].value, data['token'])
        resp = self.client.delete(f'{V1}/auth/session/')
        assert_ok(resp)
        self.assertEqual(resp.cookies['auth_token']['max-age'], 0)

    def test_password_change(self):
        self._register_verified()
        login = assert_ok(self.client.post(f'{V1}/auth/login/', {
            'email': 'a@example.com', 'password': PASSWORD}, format='json'))
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer ' + login['access'])
        assert_error(self.client.post(f'{V1}/auth/password/change/',
                                      {'new_password': 'short'}, format='json'),
                     code=40002)
        assert_ok(self.client.post(f'{V1}/auth/password/change/',
                                   {'new_password': 'NewPass123'},
                                   format='json'))
        self.client.credentials()
        assert_ok(self.client.post(f'{V1}/auth/login/', {
            'email': 'a@example.com', 'password': 'NewPass123'},
            format='json'))

    def test_bind_unknown_third_party(self):
        self._register_verified()
        login = assert_ok(self.client.post(f'{V1}/auth/login/', {
            'email': 'a@example.com', 'password': PASSWORD}, format='json'))
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer ' + login['access'])
        assert_error(self.client.post(f'{V1}/auth/bind-third-party/',
                                      {'provider': 'orcid', 'uid': 'x'},
                                      format='json'), code=40401)

    def test_methods_requires_auth(self):
        assert_error(self.client.get(f'{V1}/auth/methods/'), code=40101)


@override_settings(USE_X_ACCEL=False)
class FilesV1Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        os.environ['FILE_STORAGE_ROOT'] = TMP_STORAGE

    @classmethod
    def tearDownClass(cls):
        os.environ.pop('FILE_STORAGE_ROOT', None)
        shutil.rmtree(TMP_STORAGE, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username='fileuser',
                                             password=PASSWORD)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + _jwt(self.user))

    def test_public_tree_and_download(self):
        public = FileRecord.objects.create(
            filename='readme.txt', stored_name='pub-1', relative_path='',
            size=5, content_type='text/plain', is_public=True)
        path = public.physical_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(b'hello')

        data = assert_ok(self.client.get(f'{V1}/files/public/tree/'))
        self.assertEqual(data['files'][0]['filename'], 'readme.txt')
        self.assertIn(f'/v1/files/public/{public.id}/download/',
                      data['files'][0]['download_url'])

        resp = self.client.get(f'{V1}/files/public/{public.id}/download/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b''.join(resp.streaming_content), b'hello')
        self.assertIn('attachment', resp['Content-Disposition'])

    def test_public_download_missing(self):
        import uuid

        assert_error(self.client.get(
            f'{V1}/files/public/{uuid.uuid4()}/download/'), code=40401)

    def test_private_files_isolated(self):
        other = User.objects.create_user(username='other', password=PASSWORD)
        record = FileRecord.objects.create(
            owner=other, filename='secret.txt', stored_name='priv-1',
            relative_path='', size=1, content_type='text/plain')
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer ' + _jwt(self.user))
        assert_error(self.client.delete(f'{V1}/files/my/{record.id}/'),
                     code=40401)
        self.assertTrue(FileRecord.objects.filter(id=record.id).exists())

    def test_upload_tree_move_delete(self):
        upload = SimpleUploadedFile('notes.txt', b'abcdef',
                                    content_type='text/plain')
        data = assert_ok(self.client.post(
            f'{V1}/files/my/upload/',
            {'file': upload, 'path': 'docs/'}, format='multipart'))
        self.assertEqual(data['filename'], 'notes.txt')
        self.assertEqual(data['relative_path'], 'docs/')
        file_id = data['id']

        tree = assert_ok(self.client.get(f'{V1}/files/my/tree/'))
        self.assertEqual(tree['dirs'], ['docs'])
        docs = assert_ok(self.client.get(f'{V1}/files/my/tree/',
                                         {'path': 'docs/'}))
        self.assertEqual(docs['files'][0]['id'], file_id)

        moved = assert_ok(self.client.post(
            f'{V1}/files/my/{file_id}/move/',
            {'new_path': 'archive/', 'new_name': 'notes2.txt'},
            format='json'))
        self.assertEqual(moved['filename'], 'notes2.txt')
        self.assertEqual(moved['relative_path'], 'archive/')

        assert_ok(self.client.delete(f'{V1}/files/my/{file_id}/'))
        self.assertFalse(FileRecord.objects.filter(id=file_id).exists())

    def test_upload_same_name_conflict(self):
        for _ in range(1):
            assert_ok(self.client.post(
                f'{V1}/files/my/upload/',
                {'file': SimpleUploadedFile('dup.txt', b'a'),
                 'path': ''}, format='multipart'))
        assert_error(self.client.post(
            f'{V1}/files/my/upload/',
            {'file': SimpleUploadedFile('dup.txt', b'b'), 'path': ''},
            format='multipart'), code=40901)

    def test_upload_path_traversal(self):
        assert_error(self.client.post(
            f'{V1}/files/my/upload/',
            {'file': SimpleUploadedFile('x.txt', b'x'), 'path': '../etc/'},
            format='multipart'), code=40002)

    def test_genome_download(self):
        with tempfile.TemporaryDirectory() as base:
            target_dir = os.path.join(base, 'data', 'genome', 'G1')
            os.makedirs(target_dir)
            target = os.path.join(target_dir, 'G1.genome.fa.gz')
            with open(target, 'wb') as fh:
                fh.write(b'genome')
            with override_settings(BASE_DIR=base):
                resp = self.client.get(
                    f'{V1}/files/genome/G1/genome/')
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(b''.join(resp.streaming_content), b'genome')

    def test_genome_download_invalid_type(self):
        assert_error(self.client.get(f'{V1}/files/genome/G1/unknown/'),
                     code=40002)

    def test_genome_download_traversal(self):
        assert_error(self.client.get(f'{V1}/files/genome/../genome/'),
                     code=40002)

    def test_public_tree_aggregates_subdirs_and_hides_private(self):
        FileRecord.objects.create(
            filename='tool.zip', stored_name='pub-agg-1', relative_path='软件/',
            size=100, content_type='application/zip', is_public=True)
        FileRecord.objects.create(
            filename='deep.txt', stored_name='pub-agg-2',
            relative_path='软件/linux/', size=50,
            content_type='text/plain', is_public=True)
        FileRecord.objects.create(
            owner=self.user, filename='mine.txt', stored_name='priv-agg',
            relative_path='软件/', size=10, content_type='text/plain',
            is_public=False)
        data = assert_ok(self.client.get(f'{V1}/files/public/tree/',
                                         {'path': '软件/'}))
        self.assertEqual(data['dirs'], ['linux'])
        self.assertEqual([f['filename'] for f in data['files']], ['tool.zip'])

    def test_public_tree_rejects_traversal(self):
        for bad in ('..', '../etc', 'a/../b', '/abs'):
            assert_error(self.client.get(f'{V1}/files/public/tree/',
                                         {'path': bad}), code=40002)

    @override_settings(USE_X_ACCEL=True)
    def test_public_download_x_accel(self):
        rec = FileRecord.objects.create(
            filename='数据 set.zip', stored_name='pubdl1',
            relative_path='', size=7, content_type='application/zip',
            is_public=True)
        path = rec.physical_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(b'example')
        resp = self.client.get(f'{V1}/files/public/{rec.id}/download/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['X-Accel-Redirect'],
                         '/internal-files/public/pubdl1')
        self.assertIn('attachment', resp['Content-Disposition'])
        self.assertIn("filename*=UTF-8''", resp['Content-Disposition'])

    def test_upload_chunked_write(self):
        payload = SimpleUploadedFile('big.bin', bytes(range(256)) * 10_000)
        data = assert_ok(self.client.post(
            f'{V1}/files/my/upload/',
            {'path': '软件/linux/', 'file': payload}, format='multipart'))
        self.assertEqual(data['relative_path'], '软件/linux/')
        rec = FileRecord.objects.get(id=data['id'])
        self.assertTrue(os.path.isfile(rec.physical_path()))
        with open(rec.physical_path(), 'rb') as fh:
            self.assertEqual(fh.read(), bytes(range(256)) * 10_000)

    def test_upload_duplicate_then_replace_reuses_stored_name(self):
        first = assert_ok(self.client.post(
            f'{V1}/files/my/upload/',
            {'path': '', 'file': SimpleUploadedFile('same.txt', b'v1')},
            format='multipart'))
        old_stored = FileRecord.objects.get(id=first['id']).stored_name
        assert_error(self.client.post(
            f'{V1}/files/my/upload/',
            {'path': '', 'file': SimpleUploadedFile('same.txt', b'v2')},
            format='multipart'), code=40901)
        replaced = assert_ok(self.client.post(
            f'{V1}/files/my/upload/',
            {'path': '', 'file': SimpleUploadedFile('same.txt', b'v2-long'),
             'replace': 'true'}, format='multipart'))
        rec = FileRecord.objects.get(id=replaced['id'])
        self.assertEqual(str(rec.id), first['id'])
        self.assertEqual(rec.stored_name, old_stored)
        with open(rec.physical_path(), 'rb') as fh:
            self.assertEqual(fh.read(), b'v2-long')
        self.assertEqual(FileRecord.objects.filter(
            filename='same.txt', owner=self.user).count(), 1)

    def test_upload_requires_auth(self):
        client = APIClient()
        resp = client.post(f'{V1}/files/my/upload/', {
            'path': '', 'file': SimpleUploadedFile('x.txt', b'x'),
        }, format='multipart')
        assert_error(resp, code=40101)

    def test_delete_removes_physical_file(self):
        rec = FileRecord.objects.create(
            owner=self.user, filename='gone.txt', stored_name='del1',
            relative_path='', size=2, content_type='text/plain')
        phys = rec.physical_path()
        os.makedirs(os.path.dirname(phys), exist_ok=True)
        with open(phys, 'wb') as fh:
            fh.write(b'hi')
        assert_ok(self.client.delete(f'{V1}/files/my/{rec.id}/'))
        self.assertFalse(os.path.exists(phys))
        self.assertFalse(FileRecord.objects.filter(id=rec.id).exists())

    def test_move_updates_disk_path(self):
        rec = FileRecord.objects.create(
            owner=self.user, filename='mv.txt', stored_name='mv1',
            relative_path='old/', size=2, content_type='text/plain')
        src = rec.physical_path()
        os.makedirs(os.path.dirname(src), exist_ok=True)
        with open(src, 'wb') as fh:
            fh.write(b'zz')
        data = assert_ok(self.client.post(
            f'{V1}/files/my/{rec.id}/move/',
            {'new_path': '软件/new dir/', 'new_name': 'renamed.txt'},
            format='json'))
        self.assertEqual(data['relative_path'], '软件/new dir/')
        self.assertEqual(data['filename'], 'renamed.txt')
        self.assertFalse(os.path.exists(src))
        rec.refresh_from_db()
        new_phys = rec.physical_path()
        self.assertTrue(os.path.isfile(new_phys))
        self.assertIn(os.path.join(str(self.user.id), '软件', 'new dir', 'mv1'),
                      new_phys)

    def test_move_rejects_traversal(self):
        rec = FileRecord.objects.create(
            owner=self.user, filename='t.txt', stored_name='t1',
            relative_path='', size=1, content_type='text/plain')
        assert_error(self.client.post(
            f'{V1}/files/my/{rec.id}/move/',
            {'new_path': '../escape/', 'new_name': 'x.txt'},
            format='json'), code=40002)
        assert_error(self.client.post(
            f'{V1}/files/my/{rec.id}/move/',
            {'new_path': 'ok/', 'new_name': '../bad.txt'},
            format='json'), code=40002)
