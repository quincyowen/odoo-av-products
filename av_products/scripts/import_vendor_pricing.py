import csv

csv_path = '/mnt/extra-addons/av_products/data/product_import_templates/av_vendor_pricing_import_template.csv'

Product = env['product.template']
Manufacturer = env['av.manufacturer']
VendorPricing = env['av.vendor.pricing']
Partner = env['res.partner']


def clean(value):
    return (value or '').strip()


def parse_float(value, default=0.0):
    value = clean(value)
    if not value:
        return default
    value = value.replace('$', '').replace(',', '')
    try:
        return float(value)
    except ValueError:
        return default


def parse_int(value, default=0):
    value = clean(value)
    if not value:
        return default
    try:
        return int(float(value))
    except ValueError:
        return default


with open(csv_path, newline='', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)

    created = 0
    updated = 0
    skipped = 0

    for row_number, row in enumerate(reader, start=2):
        manufacturer_name = clean(row.get('manufacturer'))
        mpn = clean(row.get('mpn'))
        vendor_name = clean(row.get('vendor'))
        vendor_sku = clean(row.get('vendor_sku'))

        if not manufacturer_name or not mpn or not vendor_name or not vendor_sku:
            skipped += 1
            print(f"SKIPPED row {row_number}: missing manufacturer, mpn, vendor, or vendor_sku: {row}")
            continue

        manufacturer = Manufacturer.search([
            ('name', '=', manufacturer_name)
        ], limit=1)

        if not manufacturer:
            skipped += 1
            print(f"SKIPPED row {row_number}: manufacturer not found: {manufacturer_name}")
            continue

        product = Product.search([
            ('av_manufacturer_id', '=', manufacturer.id),
            ('av_mpn', '=', mpn),
        ], limit=1)

        if not product:
            skipped += 1
            print(f"SKIPPED row {row_number}: product not found: {manufacturer_name} {mpn}")
            continue

        vendor = Partner.search([
            ('name', '=', vendor_name),
            ('supplier_rank', '>', 0),
        ], limit=1)

        if not vendor:
            vendor = Partner.create({
                'name': vendor_name,
                'supplier_rank': 1,
            })
            print(f"CREATED vendor: {vendor_name}")

        vals = {
            'product_template_id': product.id,
            'vendor_id': vendor.id,
            'vendor_sku': vendor_sku,
            'dealer_cost': parse_float(row.get('dealer_cost')),
            'prompt_pay_cost': parse_float(row.get('prompt_pay_cost')),
            'map_price': parse_float(row.get('map_price')),
            'msrp': parse_float(row.get('msrp')),
            'lead_time_days': parse_int(row.get('lead_time_days')),
            'availability': clean(row.get('availability')),
            'notes': clean(row.get('notes')),
        }

        existing = VendorPricing.search([
            ('product_template_id', '=', product.id),
            ('vendor_id', '=', vendor.id),
            ('vendor_sku', '=', vendor_sku),
        ], limit=1)

        if existing:
            existing.write(vals)
            updated += 1
            print(f"UPDATED pricing: {manufacturer_name} {mpn} / {vendor_name}")
        else:
            VendorPricing.create(vals)
            created += 1
            print(f"CREATED pricing: {manufacturer_name} {mpn} / {vendor_name}")

print("Vendor pricing import complete")
print(f"Created: {created}")
print(f"Updated: {updated}")
print(f"Skipped: {skipped}")

env.cr.commit()
