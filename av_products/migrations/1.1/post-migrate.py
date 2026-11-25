"""av_products 1.0 -> 1.1 (Phase 1 catalog). Non-destructive:

* fill last_price_update on existing vendor lines from the best timestamp we have;
* write one 'baseline' price-history row per existing priced vendor line so trends
  start from today's known prices.
Stored computes (effective cost, best price, vendor counts, MPN key) are
computed by the ORM when the new columns are created.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE av_vendor_pricing
           SET last_price_update = COALESCE(last_updated, last_imported, write_date, create_date)
         WHERE last_price_update IS NULL
    """)
    cr.execute("""
        UPDATE av_vendor_pricing
           SET source_type = 'legacy_import'
         WHERE (source_type IS NULL OR source_type = 'manual')
           AND (import_source IS NOT NULL OR last_imported IS NOT NULL)
    """)
    cr.execute("""
        INSERT INTO av_vendor_price_history (
            pricing_id, product_template_id, vendor_id, vendor_sku, av_manufacturer_id,
            change_date, change_type, source_type, source_ref,
            old_dealer_cost, dealer_cost, old_prompt_pay_cost, prompt_pay_cost,
            old_map_price, map_price, old_msrp, msrp,
            create_uid, write_uid, create_date, write_date
        )
        SELECT p.id, p.product_template_id, p.vendor_id, p.vendor_sku, pt.av_manufacturer_id,
               COALESCE(p.last_price_update, now() at time zone 'UTC'), 'baseline', 'migration',
               'av_products 1.1 baseline',
               0, COALESCE(p.dealer_cost, 0), 0, COALESCE(p.prompt_pay_cost, 0),
               0, COALESCE(p.map_price, 0), 0, COALESCE(p.msrp, 0),
               1, 1, now() at time zone 'UTC', now() at time zone 'UTC'
          FROM av_vendor_pricing p
          JOIN product_template pt ON pt.id = p.product_template_id
         WHERE (COALESCE(p.dealer_cost, 0) > 0 OR COALESCE(p.prompt_pay_cost, 0) > 0
                OR COALESCE(p.map_price, 0) > 0 OR COALESCE(p.msrp, 0) > 0)
           AND NOT EXISTS (SELECT 1 FROM av_vendor_price_history h WHERE h.pricing_id = p.id)
    """)
    _logger.info('av_products 1.1: wrote %s baseline price-history rows', cr.rowcount)
