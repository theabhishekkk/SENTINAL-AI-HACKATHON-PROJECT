const form = document.querySelector("[data-scan-form]");
if (form) {
  const image = form.querySelector("input[type=file]");
  const name = form.querySelector("[data-filename]");
  const button = form.querySelector("button");
  const status = form.querySelector("[data-scan-status]");
  const initialButton = button.innerHTML;
  const initialStatus = status.textContent;

  image.addEventListener("change", () => {
    name.textContent = image.files[0]?.name ?? "Choose a still image";
  });
  form.addEventListener("submit", () => {
    button.disabled = true;
    button.textContent = "Screening…";
    status.textContent = "Processing the image and model signals.";
  });
  window.addEventListener("pageshow", () => {
    button.disabled = false;
    button.innerHTML = initialButton;
    status.textContent = initialStatus;
  });
}
