#!/bin/sh
set -eu

cd /mnt/extra-addons/av_products

echo "=== AV PRODUCT LIBRARY IMPORT RUNNER ==="
echo ""

echo "=== 1 / 4: Product import ==="
odoo shell -d avintegration < scripts/import_av_products.py

echo ""
echo "=== 2 / 4: Vendor pricing import ==="
odoo shell -d avintegration < scripts/import_vendor_pricing.py

echo ""
echo "=== 3 / 4: Product document import ==="
odoo shell -d avintegration < scripts/import_product_documents.py

echo ""
echo "=== 4 / 4: Product connector import ==="
odoo shell -d avintegration < scripts/import_product_connectors.py

echo ""
echo "=== ALL IMPORTS COMPLETE ==="
