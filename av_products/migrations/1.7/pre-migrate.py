"""v1.7: per-factor chips. Each line's old "Include in factors" value becomes every chip's value
(E / L / S, and every custom factor in post-migrate), before the ORM adds the columns with default True."""


def migrate(cr, version):
    for col in ('av_fx_extras', 'av_fx_labor', 'av_fx_shipping'):
        cr.execute(f"ALTER TABLE sale_order_line ADD COLUMN IF NOT EXISTS {col} boolean")
        cr.execute(f"UPDATE sale_order_line SET {col} = COALESCE(av_include_factors, true)")
