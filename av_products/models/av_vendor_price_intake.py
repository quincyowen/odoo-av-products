"""Shared intake engine: every source (price-list file, dealer website, API feed)
hands normalized rows to ``av.vendor.price.intake.upsert_rows`` so de-duplication,
price history and best-price logic behave the same no matter where data came from.
"""
import logging

from odoo import api, fields, models, _

from ..tools.price_list_parser import (
    PRICE_TARGETS, clean, mpn_key, parse_float, parse_int, parse_stock_status,
)

_logger = logging.getLogger(__name__)


class AvVendorPriceIntake(models.AbstractModel):
    _name = 'av.vendor.price.intake'
    _description = 'AV Vendor Price Intake Engine'

    @api.model
    def upsert_rows(self, vendor, rows, source_type='price_list', source_ref=False,
                    profile=False, dry_run=True, default_manufacturer=False,
                    create_missing_manufacturers=False, create_missing_products=False,
                    msrp_discount_pct=0.0, missing_item_action='none', max_notes=500):
        """Create/update av.vendor.pricing lines for ``vendor``.

        ``rows``: iterable of dicts keyed by target field names (see
        tools.price_list_parser.TARGET_FIELDS) with raw values; an optional
        ``__line__`` key gives the source line number for messages.
        A key that is absent means "column not supplied" and is never written;
        a blank price cell is also never written (it will not zero a price).
        Returns a dict of counters plus ``notes`` (list of str).
        """
        Product = self.env['product.template'].with_context(active_test=False)
        Manufacturer = self.env['av.manufacturer']
        Pricing = self.env['av.vendor.pricing'].with_context(
            active_test=False,
            av_price_source=source_type,
            av_price_source_ref=source_ref or False,
            av_import_profile_id=profile.id if profile else False,
        )
        stats = dict(rows=0, created=0, updated=0, unchanged=0, skipped=0, errors=0,
                     products_created=0, manufacturers_created=0, missing_flagged=0)
        notes = []

        def note(text):
            if len(notes) < max_notes:
                notes.append(text)
            elif len(notes) == max_notes:
                notes.append(_('... further details truncated.'))

        rows = list(rows)
        now = fields.Datetime.now()

        # ---------- prefetch ----------
        existing_lines = Pricing.search([('vendor_id', '=', vendor.id)])
        line_by_sku = {}
        line_by_prod_sku = {}
        for line in existing_lines:
            sku_u = (line.vendor_sku or '').strip().upper()
            line_by_sku.setdefault(sku_u, line)
            line_by_prod_sku[(line.product_template_id.id, sku_u)] = line

        keys = {mpn_key(r.get('mpn')) for r in rows if clean(r.get('mpn'))}
        keys.discard('')
        products_by_key = {}
        if keys:
            for product in Product.search([('av_mpn_key', 'in', list(keys))]):
                products_by_key.setdefault(product.av_mpn_key, Product.browse())
                products_by_key[product.av_mpn_key] |= product

        mfr_cache = {}

        def get_manufacturer(name):
            if not name:
                return default_manufacturer or Manufacturer.browse()
            low = name.lower()
            if low not in mfr_cache:
                mfr = Manufacturer.search([('name', '=ilike', name)], limit=1)
                if not mfr and create_missing_manufacturers:
                    if dry_run:
                        note(_('DRY RUN: would create manufacturer "%s"', name))
                        mfr = Manufacturer.browse()
                        mfr_cache[low] = ('dry', name)
                        return mfr
                    mfr = Manufacturer.create({'name': name})
                    stats['manufacturers_created'] += 1
                    note(_('CREATED manufacturer "%s"', name))
                mfr_cache[low] = mfr
            cached = mfr_cache[low]
            return Manufacturer.browse() if isinstance(cached, tuple) else cached

        touched_ids = set()
        seen_keys = {}

        for index, data in enumerate(rows, start=1):
            stats['rows'] += 1
            line_no = data.get('__line__', index)
            mfr_name = clean(data.get('manufacturer'))
            mpn = clean(data.get('mpn'))
            sku = clean(data.get('vendor_sku')) or mpn
            key = mpn_key(mpn)
            label = ' '.join(x for x in (mfr_name or (default_manufacturer.name if default_manufacturer else ''), mpn or sku) if x)

            if not mpn and not sku:
                stats['skipped'] += 1
                note(_('SKIPPED line %(line)s: no MPN/model or vendor SKU', line=line_no))
                continue

            try:
                with self.env.cr.savepoint(flush=not dry_run):
                    manufacturer = get_manufacturer(mfr_name)
                    if manufacturer:
                        label = ' '.join(x for x in (manufacturer.name, mpn or sku) if x)
                    would_create_mfr = bool(mfr_name and not manufacturer and dry_run
                                            and isinstance(mfr_cache.get(mfr_name.lower()), tuple))

                    # ---- match product ----
                    product = Product.browse()
                    forced_id = data.get('__product_id__')
                    if forced_id:
                        # caller already resolved the product (e.g. a reviewed preview line)
                        product = Product.browse(int(forced_id)).exists()
                    known_line = line_by_sku.get(sku.upper())
                    candidates = products_by_key.get(key, Product.browse()) if key else Product.browse()
                    if product:
                        pass
                    elif manufacturer and candidates:
                        product = candidates.filtered(lambda p: p.av_manufacturer_id == manufacturer)[:1]
                    elif not mfr_name and not default_manufacturer and len(candidates) == 1:
                        product = candidates
                    if not product and known_line:
                        product = known_line.product_template_id
                    if not product and not manufacturer and len(candidates) > 1:
                        stats['skipped'] += 1
                        note(_('SKIPPED line %(line)s: MPN %(mpn)s matches several manufacturers; map a Manufacturer column',
                               line=line_no, mpn=mpn))
                        continue

                    if not product:
                        if not create_missing_products:
                            stats['skipped'] += 1
                            note(_('SKIPPED line %(line)s: no catalog product for %(label)s (turn on "Create Missing Products" to add it)',
                                   line=line_no, label=label))
                            continue
                        if not mpn or not (manufacturer or would_create_mfr):
                            stats['skipped'] += 1
                            note(_('SKIPPED line %(line)s: cannot create product without manufacturer and MPN (%(label)s)',
                                   line=line_no, label=label))
                            continue
                        name = clean(data.get('product_name')) or label
                        if dry_run:
                            stats['products_created'] += 1
                            stats['created'] += 1
                            note(_('DRY RUN line %(line)s: would create product "%(name)s" and %(vendor)s price line',
                                   line=line_no, name=name, vendor=vendor.name))
                            continue
                        product_vals = {
                            'name': name,
                            'av_manufacturer_id': manufacturer.id,
                            'av_mpn': mpn,
                            'purchase_ok': True,
                            'av_import_source': source_ref or source_type,
                            'av_last_imported': now,
                        }
                        if clean(data.get('description')):
                            product_vals['av_short_description'] = clean(data.get('description'))
                        product = Product.create(product_vals)
                        products_by_key.setdefault(key, Product.browse())
                        products_by_key[key] |= product
                        stats['products_created'] += 1
                        note(_('CREATED product "%(name)s"', name=name))

                    # ---- build values ----
                    vals = {}
                    for target in PRICE_TARGETS:
                        if target in data:
                            value = parse_float(data.get(target))
                            if value is not None and value >= 0:
                                vals[target] = value
                    if msrp_discount_pct and 'dealer_cost' not in vals and vals.get('msrp'):
                        vals['dealer_cost'] = round(vals['msrp'] * (1 - msrp_discount_pct / 100.0), 2)
                    qty = parse_int(data.get('qty_on_hand')) if 'qty_on_hand' in data else None
                    if qty is not None:
                        vals['qty_on_hand'] = qty
                    if 'stock_status' in data or qty is not None:
                        status = parse_stock_status(data.get('stock_status'), qty)
                        if status:
                            vals['stock_status'] = status
                    if 'availability' in data:
                        vals['availability'] = clean(data.get('availability'))
                        if 'stock_status' not in vals:
                            status = parse_stock_status(data.get('availability'), qty)
                            if status:
                                vals['stock_status'] = status
                    for target in ('lead_time_days', 'moq'):
                        if target in data:
                            number = parse_int(data.get(target))
                            if number is not None:
                                vals[target] = number
                    for target in ('vendor_url', 'notes'):
                        if target in data and clean(data.get(target)):
                            vals[target] = clean(data.get(target))

                    # ---- upsert line ----
                    line = line_by_prod_sku.get((product.id, sku.upper()))
                    dup_key = (product.id, sku.upper())
                    if dup_key in seen_keys:
                        note(_('NOTE line %(line)s: same item as line %(first)s; later values win',
                               line=line_no, first=seen_keys[dup_key]))
                    seen_keys[dup_key] = line_no

                    if line:
                        changes = []
                        for fname, value in vals.items():
                            old = line[fname]
                            if isinstance(value, float):
                                if round(old or 0.0, 4) != round(value, 4):
                                    changes.append(f'{fname} {old or 0:.2f} -> {value:.2f}')
                            elif (old or False) != (value or False):
                                changes.append(f'{fname} {old or "-"} -> {value or "-"}')
                        reactivate = not line.active
                        touched_ids.add(line.id)
                        if not changes and not reactivate:
                            stats['unchanged'] += 1
                            if not dry_run:
                                line.write({'last_imported': now, 'import_source': source_ref or source_type,
                                            'import_profile_id': profile.id if profile else False})
                            continue
                        stats['updated'] += 1
                        prefix = _('DRY RUN line %s: would update', line_no) if dry_run else _('UPDATED line %s:', line_no)
                        note(f'{prefix} {label} / {vendor.name} {sku}: ' + ', '.join(changes + (['reactivated'] if reactivate else [])))
                        if not dry_run:
                            vals.update({
                                'active': True,
                                'last_imported': now,
                                'last_updated': now,
                                'import_source': source_ref or source_type,
                                'import_profile_id': profile.id if profile else False,
                            })
                            line.write(vals)
                    else:
                        stats['created'] += 1
                        if dry_run:
                            price = vals.get('dealer_cost') or vals.get('prompt_pay_cost') or 0.0
                            note(_('DRY RUN line %(line)s: would add %(vendor)s price line for %(label)s (cost %(cost).2f)',
                                   line=line_no, vendor=vendor.name, label=label, cost=price))
                            continue
                        vals.update({
                            'product_template_id': product.id,
                            'vendor_id': vendor.id,
                            'vendor_sku': sku,
                            'source_type': source_type,
                            'last_imported': now,
                            'last_updated': now,
                            'import_source': source_ref or source_type,
                            'import_profile_id': profile.id if profile else False,
                        })
                        line = Pricing.create(vals)
                        line_by_prod_sku[(product.id, sku.upper())] = line
                        line_by_sku.setdefault(sku.upper(), line)
                        touched_ids.add(line.id)
                        note(_('CREATED line %(line)s: %(vendor)s price line for %(label)s',
                               line=line_no, vendor=vendor.name, label=label))
            except Exception as exc:  # keep importing other rows
                _logger.exception('Vendor price intake failed on line %s', line_no)
                stats['errors'] += 1
                note(_('ERROR line %(line)s (%(label)s): %(err)s', line=line_no, label=label, err=exc))

        # ---------- items this profile supplied before but are missing now ----------
        if profile and missing_item_action in ('out_of_stock', 'archive'):
            missing = existing_lines.filtered(
                lambda l: l.active and l.import_profile_id == profile and l.id not in touched_ids)
            if missing:
                stats['missing_flagged'] = len(missing)
                verb = _('mark out of stock') if missing_item_action == 'out_of_stock' else _('archive')
                if dry_run:
                    note(_('DRY RUN: would %(verb)s %(n)s line(s) no longer in this file', verb=verb, n=len(missing)))
                else:
                    if missing_item_action == 'out_of_stock':
                        missing.write({'stock_status': 'out_of_stock'})
                    else:
                        missing.write({'active': False})
                    note(_('%(verb)s: %(n)s line(s) no longer in this file', verb=verb.capitalize(), n=len(missing)))

        stats['notes'] = notes
        return stats
