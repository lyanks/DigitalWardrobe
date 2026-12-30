"""Saving and deleting uploaded photos. Plain Python + Pillow, no routes.

Used by the avatar upload (auth) and the item photo upload (wardrobe),
so both follow exactly the same safety rules.
"""
import os
import uuid

from flask_babel import gettext as _
from PIL import Image, ImageChops, ImageFilter, ImageMath, ImageOps, UnidentifiedImageError

# How far (0-255, per colour channel) a pixel may be from the background
# colour and still count as background. Bigger = cuts more, also shadows.
BACKGROUND_TOLERANCE = 40
# The search runs on a copy this many pixels wide/high, then the result is
# stretched back to full size. 500 is plenty for a clean edge and keeps it
# well under a second, even on PythonAnywhere's slow free CPU.
WORK_SIZE = 500
# At least this share of the photo's border must be the background colour,
# otherwise the background is too busy (a room, a street) to cut this way.
PLAIN_EDGE_SHARE = 0.6
# Along the outline, for a garment barely different from the background,
# never count less than this as "fully garment" (see _soft_edge).
MIN_CONTRAST = 20


class InvalidImageError(ValueError):
    """The uploaded file is not an image Pillow can read."""


def upload_folder():
    """The real uploads folder, or a guest's own folder (app/guests.py)."""
    from app.guests import upload_folder as folder
    return folder()


def _check_guest_limit():
    from app.guests import MAX_PHOTOS, is_guest, photo_count
    if is_guest() and photo_count() >= MAX_PHOTOS:
        raise InvalidImageError(_("Guests can add up to %(num)d photos.", num=MAX_PHOTOS))


def background_colour(edge_pixels):
    """Guess the background colour from the pixels along the photo's border.

    The median ("the middle value once sorted") of each channel ignores
    the few border pixels the garment covers, as long as most of the
    border is background.
    """
    def middle(values):
        return sorted(values)[len(values) // 2]
    return tuple(middle([pixel[channel] for pixel in edge_pixels]) for channel in range(3))


def cut_out_background(image, tolerance=BACKGROUND_TOLERANCE):
    """Make a plain background see-through. Return an RGBA image, or None.

    Works for any plain colour: white, a grey floor, a beige bedsheet.
    1. Look at the border of the photo and pick its most typical colour.
    2. "Flood fill" (the paint bucket in a drawing program): start at every
       border pixel of that colour and spread to neighbours of the same
       colour. It stops at the garment's outline, so the same colour
       *inside* the garment (a logo, a stripe) stays: the bucket can't
       reach it from the edge.
    3. Everything the bucket reached becomes see-through.

    None means "leave the photo as it is": the border isn't one plain
    colour (a busy background: a room, a street),
    or the bucket ate almost everything (a white shirt on white).
    """
    rgb = image.convert("RGB")
    small = rgb.copy()
    small.thumbnail((WORK_SIZE, WORK_SIZE))
    width, height = small.size
    pixels = list(small.get_flattened_data())  # one long list, row after row

    border = ([(x, 0) for x in range(width)] + [(x, height - 1) for x in range(width)]
              + [(0, y) for y in range(height)] + [(width - 1, y) for y in range(height)])
    colour = background_colour([pixels[y * width + x] for x, y in border])

    def is_background(pixel):
        return all(abs(pixel[channel] - colour[channel]) <= tolerance for channel in range(3))

    starts = [y * width + x for x, y in border if is_background(pixels[y * width + x])]
    if len(starts) < PLAIN_EDGE_SHARE * len(border):
        return None

    # The bucket: a "to do" list of pixels (by their index in the long list).
    # Each one we take off, we look at its 4 neighbours and add those that
    # are background and not seen yet. This is breadth-first search.
    seen = bytearray(width * height)  # 0 = garment, 255 = background
    for index in starts:
        seen[index] = 255
    todo = starts
    while todo:
        next_todo = []
        for index in todo:
            x, y = index % width, index // width
            neighbours = []
            if x > 0: neighbours.append(index - 1)
            if x < width - 1: neighbours.append(index + 1)
            if y > 0: neighbours.append(index - width)
            if y < height - 1: neighbours.append(index + width)
            for other in neighbours:
                if not seen[other] and is_background(pixels[other]):
                    seen[other] = 255
                    next_todo.append(other)
        todo = next_todo

    share = seen.count(255) / len(seen)
    if share > 0.95:
        return None

    garment_small = ImageChops.invert(Image.frombytes("L", (width, height), bytes(seen)))
    return _soft_edge(image, rgb, garment_small, colour, tolerance)


def _soft_edge(image, rgb, garment_small, colour, tolerance):
    """Turn the small yes/no garment map into a clean see-through edge.

    Why not just stretch the map? Photo edges are soft: the last 1-3
    pixels of a garment are a mix of the garment and the background
    (anti-aliasing, JPEG, slight blur). The bucket calls those mixed
    pixels "garment", so a thin white line stayed around the cut-out.

    So along the edge only (a narrow band), every pixel is judged at
    full size by how far its colour is from the background:
      - as close as the bucket allows (tolerance): fully see-through,
      - as different as the garment next to it: fully kept,
      - in between: partly see-through.
    Then the background colour is taken back out of those half pixels
    ("decontamination"), so a half-white pixel of a black jumper turns
    into a half-see-through black pixel instead of a grey one.
    Inside the band (the core) and outside it nothing changes.
    """
    # The band is found on the small map (rank filters are slow on big
    # pictures), 2 small pixels to each side of the outline, then
    # stretched to full size.
    def full_size(small):
        return small.resize(rgb.size, Image.Resampling.BILINEAR)
    core = full_size(garment_small.filter(ImageFilter.MinFilter(5))).point(
        lambda value: 255 if value == 255 else 0)   # surely garment
    near = full_size(garment_small.filter(ImageFilter.MaxFilter(5))).point(
        lambda value: 255 if value else 0)          # garment or its edge

    # How far each pixel is from the background colour: the biggest
    # difference of its red, green and blue.
    red, green, blue = ImageChops.difference(rgb, Image.new("RGB", rgb.size, colour)).split()
    distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    # How different the garment itself is, just inside the edge: a black
    # jumper on white is far from it, a cream one only a little. A mixed
    # pixel's share of garment is then its own difference / that one.
    small_distance = distance.resize(garment_small.size, Image.Resampling.BOX)
    small_core = garment_small.filter(ImageFilter.MinFilter(3))
    garment_distance = full_size(
        ImageChops.multiply(small_distance, small_core).filter(ImageFilter.MaxFilter(7)))
    softness = ImageMath.lambda_eval(
        lambda args: args["min"](args["max"](
            (args["d"] - tolerance) * 255 / args["max"](args["g"] - tolerance, MIN_CONTRAST), 0), 255),
        d=distance.convert("F"), g=garment_distance.convert("F")).convert("L")

    alpha = ImageChops.lighter(core, ImageChops.multiply(softness, near))
    # A light blur against stairs, but it may only make pixels *more*
    # see-through: blurring outward would paint background again.
    alpha = ImageChops.darker(alpha, alpha.filter(ImageFilter.GaussianBlur(0.7)))

    cut = _remove_background_colour(image.convert("RGB"), alpha, colour)
    cut.putalpha(alpha)
    return cut


def _remove_background_colour(rgb, alpha, colour):
    """Undo the mix in half see-through pixels.

    A mixed pixel = garment * a + background * (1 - a), where a is its
    alpha (0-1). Solved for the garment colour:
        garment = background + (pixel - background) / a
    Fully kept pixels (a = 1) don't change. Pillow's ImageMath does the
    sum for every pixel at once, much faster than a Python loop.
    """
    channels = []
    for band, background in zip(rgb.split(), colour):
        fixed = ImageMath.lambda_eval(
            lambda args: args["min"](args["max"](
                background + (args["p"] - background) * 255 / args["max"](args["a"], 1), 0), 255),
            p=band.convert("F"), a=alpha.convert("F"))
        channels.append(fixed.convert("L"))
    return Image.merge("RGB", channels).convert("RGBA")


def save_image(file_storage, subfolder, max_size=1200, remove_background=False):
    """Check, shrink and save an uploaded image. Return its relative path.

    - Pillow must be able to open it, so a renamed .exe is rejected even
      if its name ends in .png.
    - The photo is turned upright (phones store rotation separately),
      shrunk to at most max_size pixels per side, and saved as JPEG.
      Re-saving also drops hidden metadata like GPS location.
    - remove_background=True cuts out a plain background (see above).
      Then it's saved as PNG instead, because JPEG can't be see-through.
    - The file gets a random name; the uploaded name is never used.
    """
    _check_guest_limit()
    try:
        image = Image.open(file_storage.stream)
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError) as error:
        raise InvalidImageError(_("That file is not a readable image.")) from error

    image.thumbnail((max_size, max_size))  # keeps proportions, never enlarges
    if _has_see_through_parts(image):
        # Already cut out (a PNG with transparency): keep it that way.
        return write_image(image.convert("RGBA"), subfolder)
    cut = cut_out_background(image) if remove_background else None
    return write_image(cut, subfolder) if cut else write_image(image.convert("RGB"), subfolder)


def cut_out_preview(file_storage, max_size=1200):
    """For the brush editor: the cut-out as an RGBA image, not saved.

    None if the background isn't plain. Raises InvalidImageError for a
    file that isn't an image. Same size rules as save_image, so what you
    edit in the browser is exactly what gets saved.
    """
    try:
        image = ImageOps.exif_transpose(Image.open(file_storage.stream))
    except (UnidentifiedImageError, OSError) as error:
        raise InvalidImageError(_("That file is not a readable image.")) from error
    image.thumbnail((max_size, max_size))
    if _has_see_through_parts(image):
        return image.convert("RGBA")  # already cut out
    return cut_out_background(image)


def _has_see_through_parts(image):
    """True if any pixel of the image is (partly) transparent."""
    if image.mode not in ("RGBA", "LA", "P"):
        return False
    alpha = image.convert("RGBA").getchannel("A")
    return alpha.getextrema()[0] < 255  # the smallest alpha value


def write_image(image, subfolder, name=None):
    """Save under a random name (or `name`): PNG if it has see-through
    parts, else JPEG. Return the path relative to the uploads folder."""
    see_through = image.mode == "RGBA"
    extension = "png" if see_through else "jpg"
    relative_path = f"{subfolder}/{name or uuid.uuid4().hex}.{extension}"
    full_path = os.path.join(upload_folder(), relative_path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    if see_through:
        image.save(full_path, "PNG", optimize=True)
    else:
        image.save(full_path, "JPEG", quality=85)
    return relative_path


def delete_image(relative_path):
    """Delete a previously saved image. Missing files are ignored."""
    if not relative_path:
        return
    full_path = os.path.join(upload_folder(), relative_path)
    if os.path.exists(full_path):
        os.remove(full_path)
