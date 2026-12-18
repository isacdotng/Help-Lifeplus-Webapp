from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings

from .cloudinary_storage import CloudinaryMediaStorage
from .notification_email import send_member_notification


class CloudinaryMediaStorageTests(SimpleTestCase):
    @patch('help_lifeplus.cloudinary_storage.cloudinary.utils.cloudinary_url', return_value=('https://res.cloudinary.com/example/image/upload/help-lifeplus/member_pictures/picture.jpg', {}))
    @patch('help_lifeplus.cloudinary_storage.cloudinary.uploader.upload')
    def test_uploaded_image_is_stored_and_served_from_cloudinary(self, upload, cloudinary_url):
        upload.return_value = {
            'resource_type': 'image', 'type': 'authenticated',
            'public_id': 'help-lifeplus/member_pictures/picture', 'format': 'jpg',
        }
        storage = CloudinaryMediaStorage()
        name = storage.save('member_pictures/picture.jpg', ContentFile(b'picture'))
        self.assertEqual(name, 'authenticated/image/help-lifeplus/member_pictures/picture.jpg')
        self.assertTrue(storage.url(name).startswith('https://res.cloudinary.com/'))
        self.assertEqual(upload.call_args.kwargs['resource_type'], 'auto')
        self.assertEqual(upload.call_args.kwargs['type'], 'authenticated')
        self.assertEqual(cloudinary_url.call_args.kwargs['resource_type'], 'image')
        self.assertTrue(cloudinary_url.call_args.kwargs['sign_url'])

    @patch('help_lifeplus.cloudinary_storage.cloudinary.uploader.upload')
    def test_raw_document_keeps_resource_type(self, upload):
        upload.return_value = {
            'resource_type': 'raw', 'type': 'authenticated',
            'public_id': 'help-lifeplus/payment_verifications/proof.pdf',
        }
        storage = CloudinaryMediaStorage()
        self.assertEqual(storage.save('payment_verifications/proof.pdf', ContentFile(b'pdf')), 'authenticated/raw/help-lifeplus/payment_verifications/proof.pdf')


class NotificationEmailTests(TestCase):
    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', SITE_DOMAIN='example.test', DEFAULT_FROM_EMAIL='help@example.test')
    def test_handler_sends_member_email_with_stable_message_id(self):
        member = SimpleNamespace(user=SimpleNamespace(email='member@example.test'))
        send_member_notification(member=member, event='stage_advanced', context={'stage': 'Pearl'}, idempotency_key='stable-id')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Pearl', mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].extra_headers['Message-ID'], '<hlp-stable-id@example.test>')
        html, mimetype = mail.outbox[0].alternatives[0]
        self.assertEqual(mimetype, 'text/html')
        self.assertIn('Pearl', html)
        self.assertIn('https://example.test/help-lifeplus/', html)
        self.assertIn('max-width:600px', html)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_notification_details_are_escaped_in_html(self):
        member = SimpleNamespace(user=SimpleNamespace(email='member@example.test', first_name='Ada'))
        send_member_notification(
            member=member, event='payout_created',
            context={'reference': '<script>alert(1)</script>'}, idempotency_key='safe-id',
        )
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>', html)


class CloudinaryModelFieldTests(TestCase):
    @override_settings(STORAGES={
        'default': {'BACKEND': 'help_lifeplus.cloudinary_storage.CloudinaryMediaStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    })
    @patch('help_lifeplus.cloudinary_storage.cloudinary.uploader.upload')
    def test_member_photo_uses_cloudinary_storage(self, upload):
        from members.tests import make_application, make_user

        upload.return_value = {
            'resource_type': 'image', 'type': 'authenticated',
            'public_id': 'help-lifeplus/member_pictures/member', 'format': 'png',
        }
        application = make_application(make_user('cloudinary-member@example.test'))
        self.assertEqual(application.profile_picture.name, 'authenticated/image/help-lifeplus/member_pictures/member.png')
