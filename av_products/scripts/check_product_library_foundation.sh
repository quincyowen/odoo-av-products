#!/bin/sh
set -eu

echo "=== AV PRODUCT LIBRARY FOUNDATION CHECK ==="
echo ""

echo "=== 1 / 6: Module installed? ==="
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT name, state, latest_version
FROM ir_module_module
WHERE name = 'av_products';
"

echo ""
echo "=== 2 / 6: Expected AV models in database ==="
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT model, name, state
FROM ir_model
WHERE model IN (
    'av.manufacturer',
    'av.category',
    'av.equipment.type',
    'av.connector.type',
    'av.product.connector',
    'av.vendor.pricing',
    'av.product.document'
)
ORDER BY model;
"

echo ""
echo "=== 3 / 6: Product form tabs present? ==="
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT
    CASE WHEN arch_db::text ILIKE '%AV Information%' THEN 'YES' ELSE 'NO' END AS has_av_information,
    CASE WHEN arch_db::text ILIKE '%av_connector_line_ids%' THEN 'YES' ELSE 'NO' END AS has_connectors,
    CASE WHEN arch_db::text ILIKE '%av_vendor_pricing_ids%' THEN 'YES' ELSE 'NO' END AS has_vendor_pricing,
    CASE WHEN arch_db::text ILIKE '%Product Documents%' THEN 'YES' ELSE 'NO' END AS has_product_documents
FROM ir_ui_view
WHERE name = 'product.template.form.av.products'
  AND model = 'product.template';
"

echo ""
echo "=== 4 / 6: Foundation row counts ==="
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT 'products_with_mpn' AS item, COUNT(*) AS count
FROM product_template
WHERE av_mpn IS NOT NULL
UNION ALL
SELECT 'manufacturers', COUNT(*)
FROM av_manufacturer
UNION ALL
SELECT 'equipment_types', COUNT(*)
FROM av_equipment_type
UNION ALL
SELECT 'vendor_pricing_rows', COUNT(*)
FROM av_vendor_pricing
UNION ALL
SELECT 'product_document_rows', COUNT(*)
FROM av_product_document
UNION ALL
SELECT 'product_connector_rows', COUNT(*)
FROM av_product_connector
UNION ALL
SELECT 'connector_type_rows', COUNT(*)
FROM av_connector_type;
"

echo ""
echo "=== 5 / 6: Recent products with AV fields ==="
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT
    pt.id,
    pt.name AS product_name,
    m.name AS manufacturer,
    pt.av_mpn,
    et.name AS equipment_type,
    pt.av_last_imported
FROM product_template pt
LEFT JOIN av_manufacturer m
    ON m.id = pt.av_manufacturer_id
LEFT JOIN av_equipment_type et
    ON et.id = pt.av_equipment_type_id
WHERE pt.av_mpn IS NOT NULL
ORDER BY pt.id DESC
LIMIT 10;
"

echo ""
echo "=== 6 / 6: Recent related foundation records ==="
echo ""
echo "--- Vendor pricing ---"
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT
    vp.id,
    pt.name AS product_name,
    rp.name AS vendor,
    vp.vendor_sku,
    vp.dealer_cost,
    vp.prompt_pay_cost,
    vp.map_price,
    vp.msrp,
    vp.availability
FROM av_vendor_pricing vp
LEFT JOIN product_template pt
    ON pt.id = vp.product_template_id
LEFT JOIN res_partner rp
    ON rp.id = vp.vendor_id
ORDER BY vp.id DESC
LIMIT 10;
"

echo ""
echo "--- Product documents ---"
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT
    d.id,
    pt.name AS product_name,
    d.name AS document_name,
    d.document_type,
    d.visibility,
    d.url,
    d.attachment_filename,
    d.notes
FROM av_product_document d
LEFT JOIN product_template pt
    ON pt.id = d.product_tmpl_id
ORDER BY d.id DESC
LIMIT 10;
"

echo ""
echo "--- Product connectors ---"
docker exec odoo_db psql -U odoo -d avintegration -c "
SELECT
    pc.id,
    pt.name AS product_name,
    ct.name AS connector_type,
    pc.direction,
    pc.quantity,
    pc.notes
FROM av_product_connector pc
LEFT JOIN product_template pt
    ON pt.id = pc.product_template_id
LEFT JOIN av_connector_type ct
    ON ct.id = pc.connector_type_id
ORDER BY pc.id DESC
LIMIT 10;
"

echo ""
echo "=== FOUNDATION CHECK COMPLETE ==="
