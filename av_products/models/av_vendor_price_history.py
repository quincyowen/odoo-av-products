from odoo import fields, models

from .av_vendor_pricing import SOURCE_TYPES


class AvVendorPriceHistory(models.Model):
    _name = 'av.vendor.price.history'
    _description = 'AV Vendor Price History'
    _order = 'change_date desc, id desc'
    _rec_name = 'pricing_id'

    pricing_id = fields.Many2one(
        'av.vendor.pricing', string='Vendor Line', required=True,
        ondelete='cascade', index=True,
    )
    product_template_id = fields.Many2one(
        related='pricing_id.product_template_id', store=True, index=True, string='Product',
    )
    vendor_id = fields.Many2one(
        related='pricing_id.vendor_id', store=True, index=True, string='Vendor',
    )
    vendor_sku = fields.Char(related='pricing_id.vendor_sku', store=True, string='Vendor SKU')
    av_manufacturer_id = fields.Many2one(
        related='pricing_id.product_template_id.av_manufacturer_id', store=True,
        string='Manufacturer',
    )

    change_date = fields.Datetime(string='Changed On', required=True, default=fields.Datetime.now, index=True)
    user_id = fields.Many2one('res.users', string='Changed By', default=lambda self: self.env.user)
    change_type = fields.Selection(
        [('create', 'New Vendor Line'), ('update', 'Price Change'), ('baseline', 'Baseline')],
        string='Change', default='update', required=True,
    )
    source_type = fields.Selection(SOURCE_TYPES, string='Source', default='manual')
    source_ref = fields.Char(string='Source Reference', help='File name, feed name or URL.')
    import_profile_id = fields.Many2one('av.vendor.import.profile', string='Import Profile', ondelete='set null')

    old_dealer_cost = fields.Float(string='Old Dealer Cost', digits='Product Price', aggregator='avg')
    dealer_cost = fields.Float(string='Dealer Cost', digits='Product Price', aggregator='avg')
    dealer_cost_change_pct = fields.Float(string='Dealer Cost Change %', digits=(16, 1), aggregator='avg')
    old_prompt_pay_cost = fields.Float(string='Old Prompt Pay', digits='Product Price', aggregator='avg')
    prompt_pay_cost = fields.Float(string='Prompt Pay Cost', digits='Product Price', aggregator='avg')
    old_map_price = fields.Float(string='Old MAP', digits='Product Price', aggregator='avg')
    map_price = fields.Float(string='MAP Price', digits='Product Price', aggregator='avg')
    old_msrp = fields.Float(string='Old MSRP', digits='Product Price', aggregator='avg')
    msrp = fields.Float(string='MSRP', digits='Product Price', aggregator='avg')
