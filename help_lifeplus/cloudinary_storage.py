from pathlib import PurePosixPath

import cloudinary.api
import cloudinary.uploader
import cloudinary.utils
import requests
from django.core.files.base import ContentFile
from django.core.files.storage import Storage


class CloudinaryMediaStorage(Storage):
    def _save(self, name, content):
        folder = PurePosixPath(name).parent
        target_folder = 'help-lifeplus' if str(folder) == '.' else f'help-lifeplus/{folder}'
        delivery_type = 'authenticated' if PurePosixPath(name).parts[0] in (
            'member_pictures', 'payment_verifications', 'users',
        ) else 'upload'
        result = cloudinary.uploader.upload(
            content, folder=target_folder, resource_type='auto', type=delivery_type,
            overwrite=False,
        )
        resource_type = result['resource_type']
        public_id = result['public_id']
        if (resource_type not in ('image', 'raw', 'video')
                or result.get('type') != delivery_type
                or not public_id.startswith('help-lifeplus/')):
            raise ValueError('Unexpected Cloudinary upload response')
        if resource_type == 'image' and result.get('format'):
            public_id += f".{result['format']}"
        prefix = 'authenticated/' if delivery_type == 'authenticated' else ''
        return f'{prefix}{resource_type}/{public_id}'

    def _open(self, name, mode='rb'):
        if mode != 'rb':
            raise ValueError('Cloudinary files can only be read in binary mode')
        response = requests.get(self.url(name), timeout=30)
        response.raise_for_status()
        return ContentFile(response.content, name=name)

    def url(self, name):
        delivery_type, resource_type, public_id = self._resource(name)
        return cloudinary.utils.cloudinary_url(
            public_id, resource_type=resource_type, type=delivery_type,
            sign_url=delivery_type == 'authenticated', secure=True,
        )[0]

    def exists(self, name):
        return False

    def size(self, name):
        delivery_type, resource_type, public_id = self._resource(name)
        if resource_type == 'image':
            public_id = public_id.rsplit('.', 1)[0]
        return cloudinary.api.resource(public_id, resource_type=resource_type, type=delivery_type)['bytes']

    def delete(self, name):
        if name:
            delivery_type, resource_type, public_id = self._resource(name)
            if resource_type == 'image':
                public_id = public_id.rsplit('.', 1)[0]
            cloudinary.uploader.destroy(public_id, resource_type=resource_type, type=delivery_type)

    @staticmethod
    def _resource(name):
        delivery_type = 'authenticated' if name.startswith('authenticated/') else 'upload'
        if delivery_type == 'authenticated':
            name = name[len('authenticated/'):]
        resource_type, separator, public_id = name.partition('/')
        if not separator or resource_type not in ('image', 'raw', 'video') or not public_id.startswith('help-lifeplus/'):
            raise ValueError('Not a Cloudinary media path')
        return delivery_type, resource_type, public_id
