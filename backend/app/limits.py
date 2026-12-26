"""Upper bounds on request size (F-13)."""

# Longest free-text field (descriptions, notes, comments, addresses).
# Columns stay `Text`; this is a request-level limit only.
FREE_TEXT_MAX_LENGTH = 10_000

# Largest request body for every route but the logo upload, which has
# its own, larger limit (see app.organizations.logo).
MAX_REQUEST_BYTES = 1024 * 1024
