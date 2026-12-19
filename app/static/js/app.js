document.addEventListener("submit", (event) => {
  setTimeout(() => {
    for (const button of event.target.querySelectorAll("button")) button.disabled = true
    if (event.submitter) event.submitter.textContent = "Please wait..."
  })
})

window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload()
})
