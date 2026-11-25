{
    'name': 'AV Library',
    'version': '1.11.0',
    'summary': 'AV product library with multi-vendor catalog, price-list imports and a Portal-style quote builder',
    'category': 'Inventory',
    'author': 'Quincy Owen Solutions, LLC',
    'license': 'LGPL-3',

    'depends': [
        'product',
        'sale',
    ],


    'assets': {
        'web.assets_backend': [
            'av_products/static/src/scss/qo_brand_variables.scss',
            'av_products/static/src/css/av_import_wizard.css',
            'av_products/static/src/scss/av_brand.scss',
            'av_products/static/src/pricelist_drop/pricelist_drop_field.js',
            'av_products/static/src/pricelist_drop/pricelist_drop_field.xml',
            'av_products/static/src/quote_builder/quote_builder.js',
            'av_products/static/src/quote_builder/quote_builder.xml',
            'av_products/static/src/quote_builder/quote_builder.scss',
            'av_products/static/src/desc_field/av_desc_field.js',
            'av_products/static/src/desc_field/av_desc_field.xml',
            'av_products/static/src/desc_field/av_desc_field.scss',
            'av_products/static/src/import_bar/av_jump_field.js',
            'av_products/static/src/import_bar/av_jump_field.xml',
            'av_products/static/src/import_bar/av_import_bar.scss',
            'av_products/static/src/actions/av_header_actions.js',
            'av_products/static/src/actions/av_header_actions.xml',
            'av_products/static/src/actions/av_header_actions.scss',
        ],
        'web.report_assets_common': [
            'av_products/static/src/report/av_quote_report.scss',
        ],
    },

    'data': [
        'security/ir.model.access.csv',

        'views/av_category_views.xml',
        'views/av_manufacturer_views.xml',
        'views/av_equipment_type_views.xml',
        'views/av_connector_type_views.xml',

        'views/av_manufacturer_menu.xml',
        'views/av_category_menu.xml',
        'views/av_equipment_type_menu.xml',
        'views/av_connector_type_menu.xml',

        'views/product_template_views.xml',
        'views/av_product_import_wizard_views.xml',
        'views/av_library_dashboard_views.xml',
        'views/av_library_import_value_wizard_views.xml',
        'views/av_library_import_issue_value_wizard_views.xml',
        'views/av_library_import_session_views.xml',

        # Phase 1: multi-vendor catalog
        'views/av_vendor_pricing_views.xml',
        'views/av_vendor_price_history_views.xml',
        'views/av_vendor_import_profile_views.xml',
        'views/av_catalog_views.xml',

        # v1.2: drop-a-file price list inbox (read by Grok Bot)
        'views/av_pricelist_inbox_views.xml',

        # v1.4: quote builder (rooms, options, accessories, factor pricing, dictation)
        'data/av_quote_data.xml',
        'views/av_quote_views.xml',
        # v1.8: QOS customer quote PDF
        'report/av_quote_report.xml',
        # v1.10: flag pop-up for price-list import rows
        'views/av_pricelist_flag_views.xml',
        # v1.11: menus, action placement, pictures, margin vs MAP, navigation
        'views/av_v111_views.xml',
    ],

    'installable': True,
    'application': True,
}
