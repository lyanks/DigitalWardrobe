"""Feature switches: turn parts of the app on and off without deleting code.

Which features are off lives in config.py (FEATURES_OFF). A switched-off
feature keeps its code, its tables and everyone's data. It just disappears:

1. Its pages answer 404 "Not Found", even if you type the address by hand.
   gate() does that for every request, using FEATURE_ENDPOINTS below.
2. Its buttons and links are hidden. Templates ask
       {% if feature_on("trips") %} ... {% endif %}
   and Python code asks feature_on("trips") the same way.

To switch a feature on: delete its name from FEATURES_OFF in config.py
(or, on the server only, add FEATURES_ON=trips,ideas to .env), then
reload the web app.
"""
from flask import abort, current_app, request

# name -> what it is (shown nowhere, just so the names make sense).
FEATURES = {
    "google_login": "Sign in with Google",
    "guest_mode": "Try it as a guest",
    "photo_editor": "Cut-out preview + the brush editor (plain background removal on save stays)",
    "ai_details": "AI fills in an item's details from its photo",
    "shop_autofill": "Fill in a wish from a shop link",
    "suggest_look": "Suggest a look (rules, weather, votes, undertone and body shape)",
    "ideas": "Ideas: saved Pinterest pins",
    "pin_ai": "Make it with my clothes (AI for pins)",
    "trips": "Trips and packing a suitcase",
    "data_export": "Download my data",
}

# The pages (Flask endpoints) that belong to each feature. "blueprint:"
# means every page of that blueprint.
FEATURE_ENDPOINTS = {
    "google_login": ["auth.google_login", "auth.google_callback"],
    # Only starting a visit: a guest who is already in can still leave.
    "guest_mode": ["guest.try_it"],
    "photo_editor": ["api.cutout_preview"],
    "ai_details": ["api.photo_details"],
    "shop_autofill": ["api.fetch_product_info"],
    # outfits.save_suggestion stays open: "Make it with my clothes" uses it too.
    "suggest_look": ["outfits.suggest_look", "outfits.wear_suggestion", "outfits.skip_suggestion"],
    "ideas": ["blueprint:ideas"],
    "pin_ai": ["ideas.suggest"],
    "trips": ["blueprint:trips"],
    "data_export": ["auth.export"],
}


def feature_on(name):
    """True if this feature is switched on. Unknown names are an error."""
    if name not in FEATURES:
        raise KeyError(f"Unknown feature {name!r}: add it to FEATURES in app/features.py")
    return name not in current_app.config["FEATURES_OFF"]


def _feature_of(endpoint, blueprint):
    for name, endpoints in FEATURE_ENDPOINTS.items():
        if endpoint in endpoints or f"blueprint:{blueprint}" in endpoints:
            yield name


def gate():
    """before_request: a switched-off feature's pages don't exist."""
    endpoint = request.endpoint or ""
    for name in _feature_of(endpoint, request.blueprint):
        if not feature_on(name):
            abort(404)


def init_app(app):
    unknown = set(app.config["FEATURES_OFF"]) - set(FEATURES)
    if unknown:
        raise RuntimeError(f"FEATURES_OFF has unknown names: {', '.join(sorted(unknown))}")
    app.before_request(gate)
    app.jinja_env.globals["feature_on"] = feature_on
