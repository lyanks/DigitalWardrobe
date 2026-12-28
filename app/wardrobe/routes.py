import io
from datetime import date
from itertools import groupby

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_babel import gettext as _
from flask_babel import lazy_gettext as _l
from flask_login import current_user, login_required
from werkzeug.datastructures import FileStorage

from app.extensions import db
from app.i18n import tr
from app.models import OWNED, WISHLIST, Category, Item
from app.services import ai
from app.services.images import InvalidImageError, delete_image, save_image
from app.services.product_page import FetchError, download_image
from app.services.stats import last_worn_date
from app import options
from app.wardrobe.choices import PRIORITIES
from app.wardrobe.forms import WISH_FIELDS, BoughtForm, DeleteForm, ItemForm
from app.features import feature_on

# url_prefix: every route below starts with /items.

def _ai_details_on():
    """AI details need a key (ai.py), the switch, and the photo editor that
    sends the photo (both in config.py's FEATURES_OFF)."""
    return ai.is_enabled() and feature_on("ai_details") and feature_on("photo_editor")


bp = Blueprint("wardrobe", __name__, url_prefix="/items")


@bp.before_request
@login_required
def require_login():
    """Runs before every route in this blueprint: the whole wardrobe is private."""


def get_own_item_or_404(item_id):
    """Load an item only if it belongs to the logged-in user.

    Someone else's item answers 404 (not 403), so nobody can even find out
    which ids exist. Every route that touches one item goes through here.
    """
    item = db.session.scalar(
        db.select(Item).filter_by(id=item_id, user_id=current_user.id)
    )
    if item is None:
        abort(404)
    return item


def _category_choices():
    """For the wardrobe filter: every category, hidden ones too."""
    return [(c.id, tr(c.name)) for c in options.categories(include_hidden=True)]


# ---------- Read: list with filters and sorting ----------

# value in the URL -> label in the dropdown. "custom" (your own
# drag-and-drop order) is the default.
SORT_OPTIONS = {
    "custom": _l("My order"),
    "newest": _l("Newest first"),
    "oldest": _l("Oldest first"),
    "name": _l("Name A–Z"),
    "name_desc": _l("Name Z–A"),
    "color": _l("Color"),
    "category": _l("Category"),
}


def _order_by(sort):
    """Translate a sort choice into ORDER BY columns."""
    if sort == "newest":
        return [Item.created_at.desc(), Item.id.desc()]
    if sort == "oldest":
        return [Item.created_at, Item.id]
    if sort == "name":
        return [db.func.lower(Item.name), Item.id]
    if sort == "name_desc":
        return [db.func.lower(Item.name).desc(), Item.id]
    if sort == "color":
        # Follow the order of the colour list (black, white, grey, ...),
        # not the alphabet. CASE turns each color name into its index.
        palette = options.values("color", include_hidden=True)
        palette_index = db.case(
            {name: index for index, name in enumerate(palette)},
            value=Item.color, else_=len(palette),
        )
        return [palette_index, db.func.lower(Item.name)]
    if sort == "category":
        # In the admin's order of categories (a small sub-query per item).
        category_position = (db.select(Category.position)
                             .where(Category.id == Item.category_id).scalar_subquery())
        return [category_position, Item.category_id, db.func.lower(Item.name)]
    return [Item.position, Item.id]  # "custom"

@bp.route("")
def index():
    # Query parameters: /items?category=2&color=blue&season=winter&q=jeans
    # request.args is a dict of everything after the "?".
    category_id = request.args.get("category", type=int)
    color = request.args.get("color", "")
    season = request.args.get("season", "")
    mood = request.args.get("mood", "")
    text = request.args.get("q", "").strip()
    sort = request.args.get("sort", "custom")
    if sort not in SORT_OPTIONS:
        sort = "custom"
    wash = request.args.get("wash", "")  # "" = any, "in" = in the wash, "clean"

    # Start with "all my items" and narrow it down one filter at a time.
    # Nothing is sent to the database until we ask for the results.
    query = Item.owned_by(current_user.id)
    if category_id:
        query = query.filter_by(category_id=category_id)
    colors = options.colors()
    seasons = options.values("season", include_hidden=True)
    if color in colors:
        query = query.filter_by(color=color)
    if season in seasons and season != "all":
        # An "all seasons" item (no season picked) also fits a winter search.
        query = query.where(Item.in_season(season))
    moods = options.values("mood", include_hidden=True)
    if mood in moods:
        query = query.where(Item.tagged("mood", mood))
    if wash == "in":
        query = query.where(Item.washing_since.is_not(None))
    elif wash == "clean":
        query = query.where(Item.washing_since.is_(None))
    if text:
        pattern = f"%{text}%"  # % = "any characters" in SQL LIKE
        query = query.where(
            Item.name.ilike(pattern) | Item.brand.ilike(pattern) | Item.notes.ilike(pattern)
        )
    items = db.session.scalars(query.order_by(*_order_by(sort))).all()

    total = db.session.scalar(
        db.select(db.func.count()).select_from(Item.owned_by(current_user.id).subquery())
    )
    return render_template(
        "wardrobe/index.html", title=_("Wardrobe"), items=items, total=total,
        categories=_category_choices(), colors=colors, seasons=seasons, moods=moods,
        filters={"category": category_id, "color": color, "season": season, "mood": mood, "q": text,
                 "wash": wash if wash in ("in", "clean") else ""},
        sort=sort, sort_options=SORT_OPTIONS, washing=_washing_count(),
    )


# ---------- Reorder (called by JavaScript, answers JSON) ----------

@bp.route("/reorder", methods=["POST"])
def reorder():
    """Save a new drag-and-drop order.

    The browser sends {"ids": [7, 3, 9]}: the cards it shows, in their new
    order. With filters on, that's only some of your items, so we reuse the
    position numbers those items already had and hand them out in the new
    order. Items you can't see keep their place.
    """
    data = request.get_json(silent=True) or {}
    ids = data.get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids) \
            or len(ids) != len(set(ids)):
        return jsonify(error="Send a list of distinct item ids."), 400

    items = db.session.scalars(
        Item.owned_by(current_user.id).where(Item.id.in_(ids))
    ).all()
    if len(items) != len(ids):
        # Some id isn't yours (or doesn't exist): change nothing.
        return jsonify(error="Unknown item."), 404

    slots = sorted(item.position for item in items)
    if len(set(slots)) != len(slots):
        # Two items share a number: renumber everything 0, 1, 2... first.
        _renumber_positions()
        slots = sorted(item.position for item in items)

    by_id = {item.id: item for item in items}
    for item_id, slot in zip(ids, slots):
        by_id[item_id].position = slot
    db.session.commit()
    return jsonify(ok=True)


def _renumber_positions():
    mine = db.session.scalars(
        Item.owned_by(current_user.id).order_by(Item.position, Item.id)
    )
    for number, item in enumerate(mine):
        item.position = number


# ---------- Create ----------

@bp.route("/new", methods=["GET", "POST"])
def create():
    form = ItemForm()
    del form.remove_photo  # nothing to remove on a new item
    _drop_fields(form, WISH_FIELDS)

    if form.validate_on_submit():
        item = Item(user_id=current_user.id, position=_first_position())
        if _fill_item_from_form(item, form):
            db.session.add(item)
            db.session.commit()
            flash(_("Added “%(name)s” to your wardrobe.", name=item.name), "success")
            return redirect(url_for("wardrobe.detail", item_id=item.id))

    return render_template("wardrobe/form.html", title=_("Add item"), form=form, item=None,
                           ai_enabled=_ai_details_on())


def _first_position():
    """New clothes go first in "My order": one place before the current first."""
    first = db.session.scalar(
        db.select(db.func.min(Item.position)).filter_by(user_id=current_user.id)
    )
    return first - 1 if first is not None else 0


def _drop_fields(form, names):
    """Remove fields that don't apply, so they're neither shown nor validated."""
    for name in names:
        delattr(form, name)


# ---------- Wishlist ----------

@bp.route("/wishlist")
def wishlist():
    # Must-haves first. "priority IS NULL" is False (0) for wishes with a
    # priority and True (1) without, so wishes with no priority go last.
    wishes = db.session.scalars(
        Item.wished_by(current_user.id)
        .order_by(Item.priority.is_(None), Item.priority, Item.created_at.desc())
    ).all()
    # [("Must have", [wish, wish]), ("Someday", [wish]), ...]. groupby only
    # joins neighbours, which works because the list is already sorted.
    groups = [
        (tr(PRIORITIES[priority]) if priority in PRIORITIES else _("No priority"),
         list(wishes_in_group))
        for priority, wishes_in_group in groupby(wishes, key=lambda wish: wish.priority)
    ]
    return render_template("wardrobe/wishlist.html", title=_("Wishlist"), groups=groups)


@bp.route("/wishlist/new", methods=["GET", "POST"])
def create_wish():
    form = ItemForm()
    _drop_fields(form, ("remove_photo", "purchase_date"))

    if form.validate_on_submit():
        item = Item(user_id=current_user.id, status=WISHLIST)
        if _fill_item_from_form(item, form):
            db.session.add(item)
            db.session.commit()
            flash(_("Added “%(name)s” to your wishlist.", name=item.name), "success")
            return redirect(url_for("wardrobe.detail", item_id=item.id))

    return render_template("wardrobe/form.html", title=_("Add a wish"), form=form, item=None,
                           ai_enabled=_ai_details_on())


@bp.route("/<int:item_id>/bought", methods=["POST"])
def bought(item_id):
    """"I bought it": the wish becomes a piece of your wardrobe.

    Same row, only the status changes, so the photo, link and price stay.
    """
    item = get_own_item_or_404(item_id)
    if not item.is_wish:
        abort(400)
    if BoughtForm().validate_on_submit():
        item.status = OWNED
        item.purchase_date = date.today()
        item.priority = None
        item.position = _first_position()
        db.session.commit()
        flash(_("“%(name)s” is in your wardrobe now. Enjoy it!", name=item.name), "success")
    return redirect(url_for("wardrobe.detail", item_id=item.id))


# ---------- Laundry ----------

def wants_json():
    """True when a script asked for JSON (fetch with Accept: application/json)."""
    return request.accept_mimetypes.best_match(["application/json", "text/html"]) == "application/json"


def _washing_count():
    """How many of your clothes are in the wash (the number on the washer)."""
    query = Item.owned_by(current_user.id).where(Item.washing_since.is_not(None))
    return db.session.scalar(db.select(db.func.count()).select_from(query.subquery()))


@bp.route("/<int:item_id>/laundry", methods=["POST"])
def laundry(item_id):
    """Put an item in the wash, or take it out again.

    The button on the item page is a toggle. The washer on the wardrobe
    page (washer.js) sends state=in, because dropping something into the
    washer should never take it out, and asks for JSON instead of a reload.
    """
    item = get_own_item_or_404(item_id)
    if item.is_wish:
        abort(400)
    if not BoughtForm().validate_on_submit():  # any FlaskForm checks the CSRF token
        abort(400)

    state = request.form.get("state")
    put_in = not item.in_wash if state not in ("in", "out") else state == "in"
    if put_in and item.in_wash:
        message, category = _("“%(name)s” is already in the wash.", name=item.name), "info"
    elif put_in:
        item.washing_since = date.today()
        message, category = _("“%(name)s” is in the wash.", name=item.name), "info"
    else:
        item.washing_since = None
        message, category = _("“%(name)s” is clean again.", name=item.name), "success"
    db.session.commit()

    if wants_json():
        return jsonify(item=item.id, in_wash=item.in_wash, message=message,
                       washing=_washing_count())
    flash(message, category)
    # Go back to the page the button was on (a safe, local address only).
    back = request.form.get("next", "")
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("wardrobe.detail", item_id=item.id)
    return redirect(back)


# ---------- Read: one item ----------

@bp.route("/<int:item_id>")
def detail(item_id):
    item = get_own_item_or_404(item_id)
    return render_template(
        "wardrobe/detail.html", title=item.name, item=item, colors=options.colors(),
        last_worn=None if item.is_wish else last_worn_date(item),
        priorities=PRIORITIES, bought_form=BoughtForm(),
    )


# ---------- Update ----------

@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
def edit(item_id):
    item = get_own_item_or_404(item_id)
    # obj=item pre-fills every field whose name matches an Item attribute.
    form = ItemForm(obj=item)
    if not item.image_path:
        del form.remove_photo
    # A wish has a shop link and price but no "bought on" date yet.
    _drop_fields(form, ("purchase_date",) if item.is_wish else WISH_FIELDS)

    if form.validate_on_submit():
        if _fill_item_from_form(item, form):
            db.session.commit()
            flash(_("Changes saved."), "success")
            return redirect(url_for("wardrobe.detail", item_id=item.id))

    return render_template("wardrobe/form.html", title=_("Edit %(name)s", name=item.name), form=form,
                           item=item, ai_enabled=_ai_details_on())


# ---------- Delete (two steps) ----------

@bp.route("/<int:item_id>/delete", methods=["GET", "POST"])
def delete(item_id):
    item = get_own_item_or_404(item_id)
    form = DeleteForm()

    # GET only shows "Are you sure?". Nothing changes until the POST.
    if form.validate_on_submit():
        delete_image(item.image_path)
        db.session.delete(item)
        db.session.commit()
        flash(_("Deleted “%(name)s”.", name=item.name), "info")
        return redirect(url_for("wardrobe.wishlist" if item.is_wish else "wardrobe.index"))

    return render_template("wardrobe/delete.html", title=_("Delete item"), item=item, form=form)


def _fill_item_from_form(item, form):
    """Copy the form into the item. Return False if the photo was invalid."""
    photo = form.photo.data
    if not photo and "image_url" in form and form.image_url.data:
        # Autofill found a photo on the shop's page: download it now and
        # treat it exactly like an upload (Pillow checks and shrinks it).
        try:
            # A filename is needed: an upload without one counts as "no file".
            photo = FileStorage(stream=io.BytesIO(download_image(form.image_url.data)),
                                filename="shop-photo")
        except FetchError as error:
            form.photo.errors.append(_("Couldn't get the shop's photo: %(error)s", error=error))
            return False
    if photo:
        try:
            new_path = save_image(photo, "items", remove_background=form.remove_background.data)
        except InvalidImageError as error:
            form.photo.errors.append(str(error))
            return False
        delete_image(item.image_path)
        item.image_path = new_path
    elif "remove_photo" in form and form.remove_photo.data:
        delete_image(item.image_path)
        item.image_path = None

    item.name = form.name.data.strip()
    item.category_id = form.category_id.data
    item.color = form.color.data
    seasons = form.seasons.data or []
    if {value for value, _label in form.seasons.choices} <= set(seasons):
        seasons = []  # every season ticked is the same as "all year"
    item.set_tags("season", seasons)
    item.set_tags("style", form.styles.data or [])
    item.set_tags("mood", form.moods.data or [])
    item.brand = (form.brand.data or "").strip() or None
    item.size = (form.size.data or "").strip() or None
    item.notes = (form.notes.data or "").strip() or None
    # `"name" in form` is True only for fields the route didn't drop.
    if "purchase_date" in form:
        item.purchase_date = form.purchase_date.data
    if "shop_url" in form:
        item.shop_url = (form.shop_url.data or "").strip() or None
        item.price = form.price.data
        item.currency = form.currency.data
        item.priority = form.priority.data or None  # 0 ("—") means no priority
    return True
