#!/bin/bash

# read the batch settings (hostname, username, password) straight from the config file,
# without writing them to a temporary file
eval "$(perl -pe 's/ *= */=/g;s/^(\w+)/export \1/;s/^\[/#[/' /var/www/ucjeps/config/uploadmedia_batch.cfg)"

# curl reads the credentials from its standard input (-K -), so they are never
# on a command line (visible to other accounts) or in this script's output
curl_credentials() {
  local credentials="${username}:${password}"
  credentials=${credentials//\\/\\\\}
  credentials=${credentials//\"/\\\"}
  printf 'user = "%s"\n' "${credentials}"
}

for CSID in `cat $1`
do
  echo curl -s -S --stderr - -X DELETE https://${hostname}/cspace-services/media/$CSID --basic
  curl_credentials | curl -s -S --stderr - -X DELETE https://${hostname}/cspace-services/media/$CSID --basic -K -
  echo
done
