#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
trap 'rm -f page-long.html page-short.html' EXIT
sed 's|<html lang="en">|<html lang="en" data-theme="dark">|' index.html >page-long.html
sed 's|</style>|main>section:not(:has(.fleet)){display:none}</style>|' page-long.html >page-short.html
for kind in long short; do
  ./render.sh "page-$kind.html" "shoestring-factory-$kind.png" 2 1280
done
python3 -B pdf.py
python3 -B linkedin.py
