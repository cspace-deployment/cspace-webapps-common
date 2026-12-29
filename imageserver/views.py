__author__ = 'jblowe'

# from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseRedirect
from common import cspace # we use the config file reading function
from common.utils import loginfo
from cspace_django_site import settings
from imageserver import serena

from os import path
from urllib.parse import quote, unquote, urlsplit
import ipaddress
import urllib
import time
import logging
import base64
import re

config = cspace.getConfig(path.join(settings.BASE_DIR, 'config'), 'imageserver')
username = config.get('connect', 'username')
password = config.get('connect', 'password')
hostname = config.get('connect', 'hostname')
realm = config.get('connect', 'realm')
protocol = config.get('connect', 'protocol')
port = config.get('connect', 'port')
port = ':%s' % port if port else ''

server = protocol + "://" + hostname + port

# see if watermarking is enabled
try:
    watermark = config.get('info', 'watermark')
    watermark = True if (watermark.lower() in 'true yes on') else False
    watermark_image = config.get('info', 'watermarkimage')
    watermark_transparency = float(config.get('info', 'watermarktransparency'))
    if watermark_transparency > 1.0 or watermark_transparency < 0.0:
        raise Exception('watermarktransparency value is invalid: %s' % watermark_transparency)
    watermark_percent = float(config.get('info', 'watermarkpercent'))
    if watermark_percent > 1.0 or watermark_percent < 0.0:
        raise Exception('watermarkpercent value is invalid: %s' % watermark_percent)
    if not path.isfile(watermark_image):
        raise Exception('could not find watermark image: %s' % watermark_image)
    loginfo('imageserver', 'watermarking enabled. transparency: %s, image: %s' % (watermark_transparency, watermark_image), {}, {})
except Exception as inst:
    watermark = False

    loginfo('imageserver', inst.args[0], {}, {})
    loginfo('imageserver', '%s' % 'configuration problem. watermarking NOT enabled.', {}, {})

imageunavailable = config.get('info', 'imageunavailable')
unavailable_mime_type = 'jpg'

try:
    unavailable_mime_type = re.search(r'^.*?\.(.*)', imageunavailable).group(1)
    if unavailable_mime_type.lower() == 'svg':
        unavailable_mime_type = 'svg+xml'
except:
    loginfo('imageserver','could not extract MIME-type for 404 image: %s; assuming "jpg"' % imageunavailable, {}, {})

try:
    derivatives_served = config.get('info', 'derivatives_served')
    derivatives_served = derivatives_served.split(',')
    loginfo('imageserver','Derivatives served: %s' % derivatives_served, {}, {})
except:
    loginfo('imageserver','No derivatives are restricted', {}, {})
    derivatives_served = None


def is_switched_off(config):
    """
    Whether imageserver.cfg switches the imageserver off. Only a clear yes does: a missing setting, or one that can't be
    understood, leaves it on.
    """
    try:
        return config.getboolean('info', 'switched_off', fallback=False)
    except ValueError:
        loginfo('imageserver', 'configuration problem. switched_off is not yes or no: images are still served', {}, {})
        return False


# while it's off, nothing is fetched from CollectionSpace: see switched_off_image
switched_off = is_switched_off(config)
if switched_off:
    loginfo('imageserver', 'switched off: no images are fetched from CollectionSpace', {}, {})

# where signed-in staff get their images: from Serena if staffimages.cfg says so, otherwise from CollectionSpace.
# if that file is there but can't be used, staff get no images until it's fixed: Serena keeps the record of who was sent
# which image, and going back to CollectionSpace would skip it without anyone noticing.
staff_links = None
staff_links_broken = False
try:
    staff_links = serena.load(path.join(settings.BASE_DIR, 'config'))
    if staff_links:
        loginfo('staffimages', 'staff images come from Serena', {}, {})
except Exception as inst:
    staff_links_broken = True
    reason = inst if isinstance(inst, serena.BadSettings) else type(inst).__name__
    loginfo('staffimages', 'configuration problem. no staff images are served: %s' % reason, {}, {})

# loosely based on https://stackoverflow.com/questions/32034160/creating-a-watermark-in-python
from wand.image import Image


def add_watermark(image1, image2):
    with Image(blob=image1) as background:
        with Image(filename=image2) as watermark:
            background_size = background.size
            watermark_size = watermark.size
            # (width, height): is the width bigger than the height?
            if background_size[0] > background_size[1]:
                background_to_watermark_ratio = float(background_size[0]) / watermark_size[0]
            else:
                background_to_watermark_ratio = float(background_size[1]) / watermark_size[1]
            watermark.transform(resize='%s%%' % int(100.0 * background_to_watermark_ratio * watermark_percent))
            background.watermark(image=watermark, transparency=watermark_transparency)
            return background.make_blob()


def for_log(address):
    """
    The part of an address, or of a path, that may be logged: no query string, and nothing that looks like an email
    address. Line breaks, spaces and other unusual characters are percent-encoded, so it can't add a line or a field.
    """
    address = re.split('[?#]', unquote(address), maxsplit=1)[0]
    address = '/'.join('-' if '@' in part else part for part in address.split('/'))
    return quote(address, safe="/:|~!$&'()*+,;=", errors='replace')


def referring_page(request):
    """
    The page that asked for the image, ready to log, or - if the browser didn't say or it can't be used. Browsers
    usually name only the site, not the page, when it's someone else's.
    """
    try:
        page = urlsplit(request.META.get('HTTP_REFERER', ''))
        host = page.hostname  # without any username and password
        if not host:
            return '-'
        try:
            ipaddress.ip_address(host)
            host = 'ip-address'
        except ValueError:
            pass
        return for_log('%s://%s%s' % (page.scheme, host, page.path))
    except ValueError:
        return '-'


def switched_off_image(request, image):
    """
    What a request that would have fetched an image gets while the imageserver is switched off: the "image unavailable"
    picture, with status 404. Browsers show the picture whatever the status is, so other sites' pages show it, not a
    broken image, while search engines and link checkers learn that the image isn't here. 404 doesn't say it's gone for
    good, as 410 would: the imageserver can be switched back on.
    """
    loginfo('imageserver', 'switched off :: - :: %s :: from %s' % (for_log(image), referring_page(request)), {}, {})
    response = unavailable_image(status=404)
    # Django would also log each 404 itself, with the path as it came
    response._has_been_logged = True
    # as for an image, so that pages that frame it or read it can show the picture too
    response['X-Frame-Options'] = 'ALLOWALL'
    response['Access-Control-Allow-Origin'] = '*'
    # never kept, so that images are back as soon as the imageserver is switched back on
    response['Cache-Control'] = 'no-store'
    return response


# @login_required()
def get_image(request, image):
    elapsedtime = time.time()
    try:
        # if the user is authenticated, they can see anything.
        # otherwise, they see only what the imageserver is configured to let them see.
        if not request.user.is_authenticated:
            image_ok = False
            # if no list of authorized derivatives is set in the config file, all are available
            if not derivatives_served:
                image_ok = True
            # otherwise if a list was specified, check to see if we can serve this derivative
            else:
                for derivative in derivatives_served:
                    if derivative in image:
                        image_ok = True
                        break
            if not image_ok:
                html = '''
            <div style="height: 90px; width: 96px; background-color: lightgray; font-size: 80%;">
            <br/>&nbsp;[not authorized]
            </div>'''
                return HttpResponse(html, content_type='text/html')

        if switched_off:
            return switched_off_image(request, image)

        passman = urllib.request.HTTPPasswordMgr()
        passman.add_password(realm, server, username, password)
        authhandler = urllib.request.HTTPBasicAuthHandler(passman)
        opener = urllib.request.build_opener(authhandler)

        unencoded_credentials = "%s:%s" % (username, password)
        auth_value = 'Basic %s' % base64.b64encode(str.encode(unencoded_credentials)).strip().decode('utf-8')
        opener.addheaders = [('Authorization', auth_value)]
        urllib.request.install_opener(opener)
        url = "%s/cspace-services/%s" % (server, image)
        f = urllib.request.urlopen(url)

        msg = 'image'
        data = f.read()
        headers = f.info()
        content_type = headers['Content-Type']
        try:
            content_disposition = headers['Content-Disposition']
        except:
            content_disposition = ''
        try:
            extractfilename = re.search('filename="(.*)"',content_disposition)
            filename = extractfilename.group(1)
        except:
            filename = ''
    except:
        msg = 'image error'
        data = open(path.join(settings.STATIC_ROOT, 'cspace_django_site/images', imageunavailable), 'r').read()
        content_type = 'image/%s' % unavailable_mime_type
        filename = imageunavailable

    if watermark:
        try:
            data = add_watermark(data, watermark_image)
        except:
            loginfo('imageserver', '%s :: %s :: %s' % ('ERROR: watermark failed', '-', url), {}, {})
    elapsedtime = time.time() - elapsedtime
    loginfo('imageserver', '%s :: %s :: %s' % (msg, '-', '%s :: %8.3f seconds' % (image, elapsedtime)), {}, {})
    response = HttpResponse(data, content_type=content_type)
    response['Content-Disposition'] = 'filename="%s"' % filename
    response['X-Frame-Options'] = 'ALLOWALL'
    response['Access-Control-Allow-Origin'] = '*'
    return response


# the only paths the staff address serves: a blob's file, or one of its derivatives
STAFF_IMAGE_PATH = re.compile(r'blobs/[0-9A-Za-z-]+/(derivatives/[0-9A-Za-z_]+/)?content')


def unavailable_image(status=403):
    """
    The museum's "image unavailable" picture, with an error status. If the picture can't be read, the response is empty.
    """
    try:
        with open(path.join(settings.STATIC_ROOT, 'cspace_django_site/images', imageunavailable), 'rb') as f:
            data = f.read()
    except Exception:
        data = b''
    return HttpResponse(data, content_type='image/%s' % unavailable_mime_type, status=status)


def redirect_to_serena(request, image):
    """
    Sends a signed-in user to Serena for the image, with a signed link. Any error refuses it.
    """
    try:
        response = HttpResponseRedirect(staff_links.link(image, request.user.get_username()))
    except Exception as inst:
        # only the error's type: its message could quote the username
        loginfo('staffimages', 'could not sign a link: %s' % type(inst).__name__, {}, {})
        return unavailable_image()
    # never the link itself: whoever has it can open the image for a minute
    loginfo('staffimages', 'sent to Serena :: - :: %s' % image, {}, {})
    return response


def get_staff_image(request, image):
    """
    Serves an image to a signed-in user, from Serena if staffimages.cfg is set up, otherwise from CollectionSpace.
    Switching the imageserver off stops only the second: links to Serena still work.
    Everyone else gets the "image unavailable" picture, not the sign-in page: a page can't show a sign-in form in place
    of an image.

    It refuses by default: only a successful check of the sign-in lets a request through, and any error refuses it.
    """
    allowed = False
    try:
        allowed = request.user.is_authenticated is True and STAFF_IMAGE_PATH.fullmatch(image) is not None
    except Exception:
        loginfo('staffimages', 'could not check the sign-in', {}, {})

    if not allowed or staff_links_broken:
        loginfo('staffimages', 'refused', {}, {})
        response = unavailable_image()
    elif staff_links:
        response = redirect_to_serena(request, image)
    else:
        response = get_image(request, image)
        # get_image lets any site's pages read and frame its images; these are for our own pages only
        del response['Access-Control-Allow-Origin']
        response['X-Frame-Options'] = 'SAMEORIGIN'

    # never kept by a shared cache, or by the browser after the user signs out
    response['Cache-Control'] = 'private, no-store'
    return response
