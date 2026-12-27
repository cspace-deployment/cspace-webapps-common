"""
Signed links that send signed-in staff to Serena, the museums' image service, for their images.

Serena trusts the signature, not the user: a link says that this webapp has checked the sign-in. It's good for a minute,
for one image at one size, and carries a code for the person instead of their username. Serena's design document,
"Internal images for signed-in staff", defines both ("The signature, version 2" and "The viewing record"):
https://github.com/ets-berkeley-edu/cspace-media-server/blob/main/docs/design.md

Off unless the config directory has a staffimages.cfg (see "Images for signed-in staff" in README.md).
"""

import base64
import configparser
import hashlib
import hmac
import re
import time
from os import path
from urllib.parse import urlencode

LINK_SECONDS = 60
MIN_KEY_LENGTH = 32

# each setting, and what it must look like. http is only for a Serena on the same computer.
SETTINGS = {
    'server': re.compile(r'https://[A-Za-z0-9.-]+(:[0-9]+)?|http://(localhost|127\.0\.0\.1)(:[0-9]+)?'),
    'museum': re.compile(r'[a-z]+'),
    'key_id': re.compile(r'[A-Za-z0-9._-]{1,64}'),
    'key': re.compile(r'\S{%d,}' % MIN_KEY_LENGTH),
    'person_key': re.compile(r'\S{%d,}' % MIN_KEY_LENGTH),
}


class BadSettings(Exception):
    """staffimages.cfg is there but can't be used. The message never has a setting's value, since some are secret."""


def load(config_directory):
    """
    The links to Serena, as staffimages.cfg sets them up, or None if there is no such file. Raises BadSettings if the
    file is there but can't be used.
    """
    filename = path.join(config_directory, 'staffimages.cfg')
    if not path.lexists(filename):
        return None
    config = configparser.RawConfigParser()
    try:
        with open(filename, encoding='utf-8') as f:
            config.read_file(f)
    except Exception as error:
        # only the error's type: its message can quote the file
        raise BadSettings('staffimages.cfg could not be read: %s' % type(error).__name__) from None

    values = {name: config.get('serena', name, fallback='') for name in SETTINGS}
    bad = [name for name, form in SETTINGS.items() if not form.fullmatch(values[name])]
    if bad:
        raise BadSettings('staffimages.cfg: missing or not valid in [serena]: %s' % ', '.join(bad))
    if values['key'] == values['person_key']:
        raise BadSettings('staffimages.cfg: key and person_key must be different')
    return StaffLinks(**values)


def sign(key, text):
    """HMAC-SHA256 in base64url, without padding."""
    digest = hmac.new(key.encode('utf-8'), text.encode('utf-8'), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


class StaffLinks:

    def __init__(self, server, museum, key_id, key, person_key):
        self.server = server
        self.museum = museum
        self.key_id = key_id
        self.key = key
        self.person_key = person_key

    def person_code(self, username):
        """The code that Serena's viewing record keeps for this person. Serena never gets the username."""
        if not username:
            raise ValueError('a staff link needs a username')
        return sign(self.person_key, username)

    def link(self, image, username, now=None):
        """The image's address at Serena, signed. image is its path from blobs/ on, already checked by the caller."""
        expires = str(int(time.time() if now is None else now) + LINK_SECONDS)
        person = self.person_code(username)
        signature = sign(self.key, '\n'.join(('v2', 'staff', self.museum, image, expires, person)))
        query = urlencode({'exp': expires, 'uid': person, 'kid': self.key_id, 'sig': signature})
        return '%s/%s/staffimages/%s?%s' % (self.server, self.museum, image, query)
