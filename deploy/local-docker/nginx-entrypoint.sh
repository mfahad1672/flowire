#!/bin/sh
# Render nginx.conf.template -> nginx.conf with the .env values, then run nginx.
# Kept in a file so ${...} placeholders never collide with Compose interpolation.
set -eu

: "${SITE_NAME:=flowire-exact.local}"
: "${FRAPPE_UPSTREAM:=frappe:8000}"
export SITE_NAME FRAPPE_UPSTREAM

envsubst '${SITE_NAME} ${FRAPPE_UPSTREAM}' \
  < /etc/nginx/nginx.conf.template \
  > /etc/nginx/nginx.conf

nginx -t
exec nginx -g 'daemon off;'
