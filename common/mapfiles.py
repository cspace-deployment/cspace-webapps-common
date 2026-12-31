"""
Hands a map's points to Berkeley Mapper through S3.

The file is saved in a private bucket, under a random name, and Berkeley Mapper gets a signed link that works for a
short time. This uses the AWS command line tool, which signs with the server's own role: there are no keys to set up.

Never log the link or the contents of the file.
"""

import re
import subprocess
from uuid import uuid4

AWS = '/usr/bin/aws'
REGION = 'us-west-2'
LINK_SECONDS = 15 * 60
TIMEOUT_SECONDS = 60


class MapFileError(Exception):
    """The file could not be handed over. The message is safe to log."""


def _aws(arguments, stdin=b''):
    # "from None", here and below: the original errors can hold the link and the contents of the file
    try:
        result = subprocess.run([AWS] + arguments + ['--region', REGION], input=stdin, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise MapFileError('aws %s %s took too long' % tuple(arguments[:2])) from None
    except OSError as error:
        raise MapFileError('could not run %s: %s' % (AWS, error.strerror)) from None
    if result.returncode != 0:
        # only the error's code, such as AccessDenied
        code = re.search(rb'\((\w+)\)', result.stderr)
        raise MapFileError('aws %s %s failed: %s' % (arguments[0], arguments[1],
                                                     code.group(1).decode() if code else result.returncode))
    return result.stdout


def share(contents, bucket, folder):
    """
    Save the contents in the bucket, and return a link to them that works for LINK_SECONDS.
    """
    if not bucket:
        raise MapFileError('BMAPPERBUCKET is not set in common.cfg')
    address = 's3://%s/%s/%s.csv' % (bucket, folder, uuid4())
    _aws(['s3', 'cp', '-', address, '--only-show-errors', '--content-type', 'text/plain; charset=utf-8'],
         contents.encode('utf-8'))
    link = _aws(['s3', 'presign', address, '--expires-in', str(LINK_SECONDS)]).decode().strip()
    if not link.startswith('https://'):
        raise MapFileError('aws s3 presign did not return a link')
    return link
