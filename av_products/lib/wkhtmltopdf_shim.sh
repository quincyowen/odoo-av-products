#!/bin/sh
# av_products v1.8: run wkhtmltopdf with an arc4random shim (kernel without getrandom(), e.g. Synology 3.10).
LIB=$(dirname "$0")
exec env LD_PRELOAD="$LIB/av_arc4random_shim.so${LD_PRELOAD:+:$LD_PRELOAD}" wkhtmltopdf "$@"
