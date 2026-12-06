"""Data binding for laboratory documents.

Document generation itself is owned by ``wekona_documents`` (see
``docs/REPO-BOUNDARIES.md``: templates, data binding, rendering and conversion all
live there, and Reli LIMS only consumes them). What stays in this app is the part that
only Reli LIMS can know: turning a Quotation / Test Request / Test Report record into
the flat context that print formats and document bindings render.

Do not add renderers, file templates or office-format writers here.
"""
