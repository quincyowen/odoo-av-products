# -*- coding: utf-8 -*-
"""v1.8: make PDF printing work on the SoundChurch NAS.

Its kernel (Synology 3.10) has no getrandom(); the Odoo 18 image's glibc 2.39 then aborts wkhtmltopdf with
"Fatal glibc error: cannot get entropy for arc4random", so no PDF (quote, invoice, e-mail attachment) can be
made. Only on such kernels, wkhtmltopdf is started through lib/wkhtmltopdf_shim.sh, which preloads a tiny
arc4random replacement reading /dev/urandom (source: lib/arc4random_shim.c). Elsewhere nothing changes."""
import errno
import logging
import os

from odoo.addons.base.models import ir_actions_report as _iar

_logger = logging.getLogger(__name__)
_LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'lib')
_WRAPPER = os.path.join(_LIB, 'wkhtmltopdf_shim.sh')
_SHIM = os.path.join(_LIB, 'av_arc4random_shim.so')


def _kernel_lacks_getrandom():
    if os.environ.get('AV_WKHTMLTOPDF_SHIM') == '1':
        return True
    try:
        os.getrandom(1, getattr(os, 'GRND_NONBLOCK', 0))
        return False
    except OSError as e:
        return e.errno == errno.ENOSYS
    except Exception:
        return False


if _kernel_lacks_getrandom() and not getattr(_iar._get_wkhtmltopdf_bin, '_av_shim', False):
    _orig_bin = _iar._get_wkhtmltopdf_bin

    def _get_wkhtmltopdf_bin():
        real = _orig_bin()
        if real and os.access(_WRAPPER, os.X_OK) and os.path.exists(_SHIM):
            return _WRAPPER
        return real

    _get_wkhtmltopdf_bin._av_shim = True
    _iar._get_wkhtmltopdf_bin = _get_wkhtmltopdf_bin
    _logger.info('av_products: kernel has no getrandom(); wkhtmltopdf runs through %s', _WRAPPER)
