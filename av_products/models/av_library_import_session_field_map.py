"""Field-map tables used by av.library.import.session.

The import session stores each CSV column's match as a *canonical* AV Library
target (see TARGET_FIELD_SELECTION in av_library_import_session.py), e.g.
``connector_direction`` or ``document_url``.  The single-type import engines in
av.product.import.wizard, however, read the column names used by their own CSV
templates (``direction``, ``url``, ``notes`` ...).  The full-library engine
reads the canonical names directly.

This module holds the two translation tables:

* IMPORT_TYPE_HEADER_ALIASES: normalized CSV header -> canonical target, per
  import type.  Used when auto-matching columns, so that generic headers such
  as ``notes`` or ``direction`` land on the right canonical target for the
  chosen import type.
* IMPORT_TYPE_ENGINE_COLUMNS: canonical target -> column name expected by the
  import engine, per import type.  Used when building the mapped CSV that is
  handed to av.product.import.wizard.

No Odoo model is defined here (the field-map model itself lives in
av_library_import_session.py).
"""

IMPORT_TYPE_HEADER_ALIASES = {
    'vendor_pricing': {
        'notes': 'vendor_notes',
        'importsource': 'vendor_import_source',
        'importnotes': 'vendor_import_notes',
    },
    'product_documents': {
        'notes': 'document_notes',
        'visibility': 'document_visibility',
        'url': 'document_url',
    },
    'product_connectors': {
        'notes': 'connector_notes',
        'direction': 'connector_direction',
        'quantity': 'connector_quantity',
    },
}

IMPORT_TYPE_ENGINE_COLUMNS = {
    'vendor_pricing': {
        'vendor_notes': 'notes',
        'vendor_import_source': 'import_source',
        'vendor_import_notes': 'import_notes',
    },
    'product_documents': {
        'document_visibility': 'visibility',
        'document_url': 'url',
        'document_notes': 'notes',
    },
    'product_connectors': {
        'connector_direction': 'direction',
        'connector_quantity': 'quantity',
        'connector_notes': 'notes',
    },
}


def header_alias_for(import_type, normalized_header):
    """Return the canonical target for a normalized header, or None."""
    return IMPORT_TYPE_HEADER_ALIASES.get(import_type or '', {}).get(normalized_header)


def engine_column_for(import_type, canonical_target):
    """Return the column name the import engine expects for a canonical target."""
    return IMPORT_TYPE_ENGINE_COLUMNS.get(import_type or '', {}).get(canonical_target, canonical_target)
