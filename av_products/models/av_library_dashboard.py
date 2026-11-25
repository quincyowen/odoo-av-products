import base64
import os

from odoo import fields, models
from odoo.tools.misc import file_path


class AvLibraryDashboard(models.Model):
    _name = 'av.library.dashboard'
    _description = 'AV Library Dashboard'

    name = fields.Char(default='AV Library Dashboard', required=True)

    def _open_action(self, name, res_model, view_mode='list,form', domain=None):
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': res_model,
            'view_mode': view_mode,
            'target': 'current',
            'domain': domain or [],
        }

    def action_open_products(self):
        return self._open_action('Products', 'product.template')

    def action_open_manufacturers(self):
        return self._open_action('Manufacturers', 'av.manufacturer')

    def action_open_categories(self):
        return self._open_action('Categories', 'av.category')

    def action_open_equipment_types(self):
        return self._open_action('Equipment Types', 'av.equipment.type')

    def action_open_connector_types(self):
        return self._open_action('Connector Types', 'av.connector.type')

    def action_open_catalog(self):
        return self.env.ref('av_products.action_av_catalog_products').read()[0]

    def action_open_vendor_comparison(self):
        return self.env.ref('av_products.action_av_vendor_comparison').read()[0]

    def action_open_price_history(self):
        return self.env.ref('av_products.action_av_vendor_price_history').read()[0]

    def action_open_vendor_import_profiles(self):
        return self.env.ref('av_products.action_av_vendor_import_profiles').read()[0]

    def action_open_vendor_price_list_import(self):
        return self._open_import_wizard('av_products.action_av_vendor_price_import_wizard')

    def action_open_import_sessions(self):
        return self.env.ref('av_products.action_av_library_import_sessions').read()[0]

    def _open_import_wizard(self, xmlid):
        action = self.env.ref(xmlid).read()[0]
        action['target'] = 'new'
        return action

    def action_open_full_library_import(self):
        return self._open_import_wizard('av_products.action_av_product_import_wizard')

    def action_open_product_import(self):
        return self._open_import_wizard('av_products.action_av_products_import_wizard')

    def action_open_vendor_pricing_import(self):
        return self._open_import_wizard('av_products.action_av_vendor_pricing_import_wizard')

    def action_open_product_documents_import(self):
        return self._open_import_wizard('av_products.action_av_product_documents_import_wizard')

    def action_open_product_connectors_import(self):
        return self._open_import_wizard('av_products.action_av_product_connectors_import_wizard')

    def _download_template(self, filename):
        self.ensure_one()

        # get_module_resource() is deprecated since Odoo 17; use file_path().
        try:
            template_path = file_path(f'av_products/static/templates/{filename}')
        except (FileNotFoundError, ValueError):
            template_path = False

        if not template_path or not os.path.exists(template_path):
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Template not found',
                    'message': f'Could not find template file: {filename}',
                    'type': 'danger',
                    'sticky': False,
                },
            }

        with open(template_path, 'rb') as f:
            data = f.read()

        Attachment = self.env['ir.attachment'].sudo()

        attachment = Attachment.search([
            ('name', '=', filename),
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
        ], limit=1)

        vals = {
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(data),
            'res_model': self._name,
            'res_id': self.id,
            'mimetype': 'text/csv',
        }

        if attachment:
            attachment.write(vals)
        else:
            attachment = Attachment.create(vals)

        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    def action_download_full_library_template(self):
        return self._download_template('av_full_library_import_template.csv')

    def action_download_product_template(self):
        return self._download_template('av_product_import_template.csv')

    def action_download_vendor_pricing_template(self):
        return self._download_template('av_vendor_pricing_import_template.csv')

    def action_download_product_documents_template(self):
        return self._download_template('av_product_documents_import_template.csv')

    def action_download_product_connectors_template(self):
        return self._download_template('av_product_connectors_import_template.csv')
