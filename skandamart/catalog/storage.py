"""Cloudflare R2, with a clear message when a picture can't be stored."""
import logging

from botocore.exceptions import BotoCoreError, ClientError
from storages.backends.s3 import S3Storage

log = logging.getLogger('skandamart.pictures')


class StorageProblem(Exception):
    pass


REASONS = {
    'NoSuchBucket': 'the bucket in R2_BUCKET doesn’t exist', 'InvalidAccessKeyId': 'R2_ACCESS_KEY_ID isn’t right', 'SignatureDoesNotMatch': 'R2_SECRET_ACCESS_KEY isn’t right',
    'AccessDenied': 'the R2 token isn’t allowed to write to this bucket', 'Unauthorized': 'the R2 keys aren’t accepted',
}


def reason(error):
    if isinstance(error, ClientError):
        code = error.response.get('Error', {}).get('Code', '')
        return REASONS.get(code, f'R2 answered “{code}”')
    return 'R2 can’t be reached. Check R2_ACCOUNT_ID and the internet connection'


class R2Storage(S3Storage):
    def _save(self, name, content):
        try:
            return super()._save(name, content)
        except (BotoCoreError, ClientError) as error:
            log.exception('Picture not stored in R2')
            raise StorageProblem(reason(error)) from error

    def delete(self, name):
        try:
            super().delete(name)
        except (BotoCoreError, ClientError):
            log.exception('Old picture %s is still in R2', name)  # not worth stopping anyone for
