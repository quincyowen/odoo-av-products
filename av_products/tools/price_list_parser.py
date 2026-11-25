"""Vendor price-list parsing helpers.

Pure Python: no Odoo imports, so this can be tested outside Odoo.
Reads CSV / XLSX (openpyxl) / XLS (xlrd, if installed) into a list of
row dicts keyed by the header text found on ``header_row``.
"""
import csv
import io
import re

# Canonical target fields a vendor column can map to.
TARGET_FIELDS = [
    ('manufacturer', 'Manufacturer / Brand'),
    ('mpn', 'Manufacturer Part Number (MPN / Model)'),
    ('vendor_sku', 'Vendor SKU / Item #'),
    ('product_name', 'Product Name'),
    ('description', 'Description'),
    ('dealer_cost', 'Dealer Cost'),
    ('prompt_pay_cost', 'Prompt Pay Cost'),
    ('map_price', 'MAP Price'),
    ('msrp', 'MSRP / List Price'),
    ('qty_on_hand', 'Quantity On Hand'),
    ('stock_status', 'Stock Status'),
    ('availability', 'Availability (text)'),
    ('lead_time_days', 'Lead Time (Days)'),
    ('moq', 'Minimum Order Qty'),
    ('vendor_url', 'Vendor Product URL'),
    ('notes', 'Notes'),
    ('ignore', '(Ignore this column)'),
]

PRICE_TARGETS = ('dealer_cost', 'prompt_pay_cost', 'map_price', 'msrp')

# Header aliases (normalized: lowercase alnum only) -> target field.
HEADER_ALIASES = {
    'manufacturer': 'manufacturer', 'mfr': 'manufacturer', 'mfg': 'manufacturer',
    'brand': 'manufacturer', 'make': 'manufacturer',
    'manufacturername': 'manufacturer', 'brandname': 'manufacturer',
    'mpn': 'mpn', 'model': 'mpn', 'modelnumber': 'mpn', 'modelno': 'mpn',
    'partnumber': 'mpn', 'partno': 'mpn', 'mfrpart': 'mpn', 'mfrpartnumber': 'mpn',
    'mfgpart': 'mpn', 'mfgpartnumber': 'mpn', 'manufacturerpartnumber': 'mpn',
    'vpn': 'mpn', 'modelname': 'mpn', 'mfrmodel': 'mpn',
    'sku': 'vendor_sku', 'vendorsku': 'vendor_sku', 'itemnumber': 'vendor_sku',
    'item': 'vendor_sku', 'itemno': 'vendor_sku', 'itemcode': 'vendor_sku',
    'distributorsku': 'vendor_sku', 'suppliersku': 'vendor_sku', 'adisku': 'vendor_sku',
    'catalognumber': 'vendor_sku', 'stocknumber': 'vendor_sku', 'productcode': 'vendor_sku',
    'name': 'product_name', 'productname': 'product_name', 'title': 'product_name',
    'description': 'description', 'shortdescription': 'description',
    'longdescription': 'description', 'itemdescription': 'description',
    'cost': 'dealer_cost', 'dealercost': 'dealer_cost', 'dealer': 'dealer_cost',
    'dealerprice': 'dealer_cost', 'yourprice': 'dealer_cost', 'yourcost': 'dealer_cost',
    'netprice': 'dealer_cost', 'net': 'dealer_cost', 'netcost': 'dealer_cost',
    'unitcost': 'dealer_cost', 'price': 'dealer_cost', 'sellprice': 'dealer_cost',
    'integratorprice': 'dealer_cost', 'resellerprice': 'dealer_cost',
    'promptpay': 'prompt_pay_cost', 'promptpaycost': 'prompt_pay_cost',
    'promptpayprice': 'prompt_pay_cost', 'cashprice': 'prompt_pay_cost',
    'map': 'map_price', 'mapprice': 'map_price', 'umrp': 'map_price', 'imap': 'map_price',
    'msrp': 'msrp', 'list': 'msrp', 'listprice': 'msrp', 'retail': 'msrp',
    'retailprice': 'msrp', 'srp': 'msrp', 'suggestedretail': 'msrp',
    'qty': 'qty_on_hand', 'qtyonhand': 'qty_on_hand', 'onhand': 'qty_on_hand',
    'quantity': 'qty_on_hand', 'qtyavailable': 'qty_on_hand', 'available': 'qty_on_hand',
    'inventory': 'qty_on_hand', 'qtyavail': 'qty_on_hand', 'avail': 'qty_on_hand',
    'qoh': 'qty_on_hand', 'stockonhand': 'qty_on_hand', 'onhandqty': 'qty_on_hand',
    'availableqty': 'qty_on_hand', 'totalavailable': 'qty_on_hand', 'stocklevel': 'qty_on_hand', 'stockqty': 'qty_on_hand', 'quantityavailable': 'qty_on_hand',
    'stock': 'stock_status', 'stockstatus': 'stock_status', 'status': 'stock_status',
    'instock': 'stock_status', 'inventorystatus': 'stock_status',
    'availability': 'availability',
    'leadtime': 'lead_time_days', 'leadtimedays': 'lead_time_days', 'lead': 'lead_time_days',
    'moq': 'moq', 'minqty': 'moq', 'minimumorder': 'moq', 'minimumorderqty': 'moq',
    'url': 'vendor_url', 'link': 'vendor_url', 'producturl': 'vendor_url',
    'notes': 'notes', 'note': 'notes', 'comments': 'notes',
}


def norm_header(text):
    return re.sub(r'[^a-z0-9]', '', str(text or '').lower())


def guess_target(header):
    """Best-guess target field for a header, or None."""
    return HEADER_ALIASES.get(norm_header(header))


def mpn_key(value):
    """Normalized MPN used for de-duplication: upper-case, alphanumerics only.

    'MXA920W-S', 'mxa920w s' and 'MXA920WS' all map to 'MXA920WS'.
    """
    return re.sub(r'[^A-Z0-9]', '', str(value or '').upper())


def clean(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def parse_float(value):
    """Return float or None (blank / unparseable). Handles $, commas, (neg)."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = clean(value)
    if not text:
        return None
    neg = text.startswith('(') and text.endswith(')')
    text = re.sub(r'[^0-9.\-]', '', text)
    if text in ('', '.', '-', '-.'):
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return -number if neg else number


def parse_int(value):
    number = parse_float(value)
    return None if number is None else int(round(number))


STOCK_STATUS_VALUES = [
    ('in_stock', 'In Stock'),
    ('limited', 'Limited'),
    ('backorder', 'Backorder'),
    ('out_of_stock', 'Out of Stock'),
    ('special_order', 'Special Order'),
    ('discontinued', 'Discontinued'),
    ('unknown', 'Unknown'),
]


def parse_stock_status(value, qty=None):
    """Map free-text stock wording (and/or a qty) to a stock_status key."""
    text = clean(value).lower()
    if text in dict(STOCK_STATUS_VALUES):
        return text  # already a normalized key (e.g. from the price-list inbox)
    if text:
        if any(w in text for w in ('discontinu', 'eol', 'end of life', 'obsolete')):
            return 'discontinued'
        if any(w in text for w in ('back order', 'backorder', 'b/o', 'backordered')):
            return 'backorder'
        if any(w in text for w in ('special order', 'drop ship', 'dropship', 'non-stock', 'non stock', 'factory')):
            return 'special_order'
        if any(w in text for w in ('out of stock', 'out-of-stock', 'oos', 'unavailable', 'sold out', 'not available', 'not in stock')) or text in ('no', 'n', 'false', 'out'):
            return 'out_of_stock'
        if any(w in text for w in ('limited', 'low stock', 'low')):
            return 'limited'
        if any(w in text for w in ('in stock', 'instock', 'available', 'ships', 'yes')) or text in ('y', 'true', 'x'):
            return 'in_stock'
        number = parse_float(text)
        if number is not None:
            qty = number
    if qty is not None:
        return 'in_stock' if qty > 0 else 'out_of_stock'
    return 'unknown' if text else None


def _rows_from_matrix(matrix, header_row):
    """matrix: list of lists. header_row is 1-based."""
    if len(matrix) < header_row:
        return [], []
    headers = [clean(h) for h in matrix[header_row - 1]]
    # De-duplicate blank / repeated headers so no column is silently lost.
    seen = {}
    final_headers = []
    for idx, header in enumerate(headers):
        header = header or f'Column {idx + 1}'
        if header in seen:
            seen[header] += 1
            header = f'{header} ({seen[header]})'
        else:
            seen[header] = 1
        final_headers.append(header)
    rows = []
    for line_no, raw in enumerate(matrix[header_row:], start=header_row + 1):
        raw = list(raw or [])
        if not any(clean(v) for v in raw):
            continue
        row = {}
        for idx, header in enumerate(final_headers):
            row[header] = raw[idx] if idx < len(raw) else None
        row['__line__'] = line_no
        rows.append(row)
    return final_headers, rows


def detect_file_type(filename, content):
    name = (filename or '').lower()
    if name.endswith('.xlsx') or name.endswith('.xlsm'):
        return 'xlsx'
    if name.endswith('.xls'):
        return 'xls'
    if name.endswith(('.csv', '.txt', '.tsv')):
        return 'csv'
    if content[:2] == b'PK':
        return 'xlsx'
    if content[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        return 'xls'
    return 'csv'


def read_table(content, filename='', file_type='auto', header_row=1,
               sheet_name=None, delimiter=None, encoding='utf-8-sig'):
    """Return (headers, rows). ``content`` is raw bytes."""
    header_row = max(int(header_row or 1), 1)
    if not file_type or file_type == 'auto':
        file_type = detect_file_type(filename, content)

    if file_type == 'xlsx':
        try:
            import openpyxl
        except ImportError as exc:
            raise ValueError('openpyxl is not installed; cannot read .xlsx files') from exc
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            if sheet_name:
                if sheet_name not in workbook.sheetnames:
                    raise ValueError(f'Sheet "{sheet_name}" not found. Sheets: {", ".join(workbook.sheetnames)}')
                sheet = workbook[sheet_name]
            else:
                sheet = workbook.worksheets[0]
            matrix = [list(r) for r in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
        return _rows_from_matrix(matrix, header_row)

    if file_type == 'xls':
        try:
            import xlrd
        except ImportError as exc:
            raise ValueError('xlrd is not installed; save the file as .xlsx or .csv') from exc
        book = xlrd.open_workbook(file_contents=content)
        sheet = book.sheet_by_name(sheet_name) if sheet_name else book.sheet_by_index(0)
        matrix = [sheet.row_values(i) for i in range(sheet.nrows)]
        return _rows_from_matrix(matrix, header_row)

    # CSV / delimited text
    text = None
    for enc in [encoding or 'utf-8-sig', 'utf-8-sig', 'cp1252', 'latin-1']:
        try:
            text = content.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if text is None:
        raise ValueError('Could not decode the file text')
    if delimiter in ('\\t', 'tab'):
        delimiter = '\t'
    if not delimiter:
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|').delimiter
        except csv.Error:
            delimiter = ','
    matrix = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    return _rows_from_matrix(matrix, header_row)


def map_row(row, column_map):
    """column_map: {source header: target}. Returns {target: raw value}.

    Only targets whose column exists in the file are returned, so callers can
    tell 'column missing' (key absent) from 'cell blank' (value '').
    If several columns map to one target, the first non-blank wins.
    """
    out = {}
    for source, target in column_map.items():
        if not target or target == 'ignore' or source not in row:
            continue
        value = row.get(source)
        if target not in out or (clean(out[target]) == '' and clean(value) != ''):
            out[target] = value
    return out
