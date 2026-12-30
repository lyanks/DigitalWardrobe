// Show the photo you picked, right under the "Choose file" button.
//
// A file input on its own only shows the file's name. When you pick a
// photo, URL.createObjectURL gives the browser a temporary address for
// that file on your computer (nothing is uploaded yet), and the <img>
// below the input shows it. On the edit page the new photo takes the
// place of the current one, so you see what will be saved.
//
// Used while the brush editor (photo_review.js) is switched off; the
// editor shows the photo itself.

const picker = document.querySelector("[data-photo-preview]");

if (picker) {
  const input = picker.closest("form").elements.photo;
  const current = document.querySelector("[data-current-photo]");
  let address = null;

  input.addEventListener("change", () => {
    if (address) URL.revokeObjectURL(address);  // free the previous one
    const file = input.files[0];
    if (!file || !file.type.startsWith("image/")) {
      address = null;
      picker.hidden = true;
      if (current) current.hidden = false;
      return;
    }
    address = URL.createObjectURL(file);
    picker.src = address;
    picker.hidden = false;
    if (current) current.hidden = true;
  });
}
