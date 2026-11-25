"""av_products 1.10.2: flagged rows that start unticked and are ticked now were answered by hand -> mark them reviewed."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE av_pricelist_inbox_line l SET reviewed = TRUE
          FROM av_pricelist_inbox i
         WHERE l.inbox_id = i.id AND i.state = 'preview' AND l.needs_review AND l.include
           AND COALESCE(l.reviewed, FALSE) = FALSE
    """)
    _logger.info("av_products 1.10.2: %s ticked flagged row(s) marked reviewed", cr.rowcount)
