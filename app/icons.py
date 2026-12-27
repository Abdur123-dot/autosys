"""Icon names for the templates.

The app uses Phosphor icons (regular weight, vendored in app/static/vendor/phosphor):
    <i class="ph ph-wrench" aria-hidden="true"></i>

Older templates and macros pass Bootstrap Icons names (for example
page_header(..., "speedometer2")). The `ph` template filter turns such a name
into its Phosphor equivalent, and leaves a name that is already a Phosphor name
unchanged, so both kinds can be passed to a macro.
"""

# Bootstrap Icons name -> Phosphor name.
BOOTSTRAP_TO_PHOSPHOR = {
    "arrow-clockwise": "arrow-clockwise",
    "arrow-left-right": "arrows-left-right",
    "arrow-repeat": "arrow-clockwise",
    "bar-chart": "chart-bar",
    "bar-chart-line": "chart-bar",
    "box-arrow-in-down": "tray-arrow-down",
    "box-arrow-right": "sign-out",
    "box-seam": "package",
    "car-front": "car",
    "caret-down-fill": "caret-down",
    "caret-up-fill": "caret-up",
    "check-circle": "check-circle",
    "check-circle-fill": "check-circle",
    "check2-circle": "check-circle",
    "chevron-expand": "caret-up-down",
    "clipboard2-check": "clipboard-text",
    "clipboard2-pulse": "clipboard-text",
    "clock-history": "clock-counter-clockwise",
    "cpu": "cpu",
    "download": "download-simple",
    "exclamation-circle": "warning-circle",
    "exclamation-triangle": "warning",
    "exclamation-triangle-fill": "warning",
    "file-earmark-x": "file-x",
    "filetype-csv": "file-csv",
    "gear": "gear",
    "graph-up": "chart-line-up",
    "graph-up-arrow": "chart-line-up",
    "hourglass-split": "hourglass",
    "house": "house",
    "inbox": "tray",
    "info-circle": "info",
    "info-circle-fill": "info",
    "journal-text": "notebook",
    "journal-x": "file-x",
    "lightbulb": "lightbulb",
    "list-check": "list-checks",
    "list-ul": "list-bullets",
    "patch-check-fill": "seal-check",
    "pencil": "pencil-simple",
    "pencil-square": "pencil-simple-line",
    "person-circle": "user-circle",
    "person-plus": "user-plus",
    "pie-chart": "chart-pie",
    "plus-circle": "plus-circle",
    "plus-lg": "plus",
    "search": "magnifying-glass",
    "shield-lock": "lock-key",
    "signpost-split": "signpost",
    "speedometer2": "gauge",
    "trash": "trash",
    "triangle-fill": "triangle",
    "ui-checks": "list-checks",
    "wrench-adjustable-circle": "wrench",
    "x-circle": "x-circle",
    "x-octagon": "x-circle",
}


def to_phosphor(name):
    """Phosphor icon name for a Bootstrap Icons (or Phosphor) name."""
    return BOOTSTRAP_TO_PHOSPHOR.get(name, name)
