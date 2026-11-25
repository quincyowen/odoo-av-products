import os

from odoo import http
from odoo.http import request, content_disposition


class AvProductTemplateDownloadController(http.Controller):

    _allowed_templates = {
        'full_library': 'av_full_library_import_template.csv',
        'products': 'av_product_import_template.csv',
        'vendor_pricing': 'av_vendor_pricing_import_template.csv',
        'product_documents': 'av_product_documents_import_template.csv',
        'product_connectors': 'av_product_connectors_import_template.csv',
    }

    @http.route('/av_products/import_template/<string:template_key>', type='http', auth='user', website=False)
    def download_import_template(self, template_key, **kwargs):
        filename = self._allowed_templates.get(template_key)

        if not filename:
            return request.not_found()

        module_path = '/mnt/extra-addons/av_products'
        file_path = os.path.join(module_path, 'static', 'templates', filename)

        if not os.path.exists(file_path):
            return request.not_found()

        with open(file_path, 'rb') as f:
            data = f.read()

        headers = [
            ('Content-Type', 'text/csv; charset=utf-8'),
            ('Content-Disposition', content_disposition(filename)),
        ]

        return request.make_response(data, headers=headers)
