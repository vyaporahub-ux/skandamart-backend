// Small helpers for the admin panel. Pages also work without this file, apart from dialogs.
const all = (selector, root = document) => [...root.querySelectorAll(selector)]
const on = (selector, event, run) => all(selector).forEach((el) => el.addEventListener(event, (e) => run(el, e)))

// Menu on phones
on('[data-menu]', 'click', (button) => {
  const open = button.getAttribute('aria-expanded') !== 'true'
  button.setAttribute('aria-expanded', open)
  document.getElementById('admin-menu').toggleAttribute('data-open', open)
})

// Dialogs
on('[data-dialog]', 'click', (button) => document.getElementById(button.dataset.dialog).showModal())
on('dialog [data-close]', 'click', (button, event) => { event.preventDefault(); button.closest('dialog').close() })
all('dialog[data-open]').forEach((dialog) => {
  dialog.showModal()
  dialog.querySelector('[aria-invalid=true]')?.focus()
  // The address says which record is open, so take that away when it closes.
  dialog.addEventListener('close', () => dialog.dataset.leave && history.replaceState(null, '', dialog.dataset.leave))
})

// Tables: the whole row opens the record
on('tr[data-href]', 'click', (row, event) => {
  if (!event.target.closest('a, button, input, select, label') && !getSelection().toString()) window.location.href = row.dataset.href
})

// Filters apply as soon as one changes, and empty ones stay out of the address
on('form[data-filters]', 'change', (form) => form.requestSubmit())
on('form[data-filters]', 'submit', (form) => all('input, select', form).forEach((el) => { el.disabled = !el.value }))
// Coming back with the back button can restore the page as it was left.
window.addEventListener('pageshow', () => {
  all('form[data-filters] :disabled').forEach((el) => { el.disabled = false })
  all('button[data-sent]').forEach((el) => { el.disabled = false; el.removeAttribute('data-sent'); if (el.dataset.label) el.textContent = el.dataset.label })
})

// Stop a second tap from sending a form twice
document.addEventListener('submit', (event) => {
  const button = event.submitter
  if (!button || event.target.matches('[data-filters]')) return
  setTimeout(() => {
    button.disabled = true
    button.dataset.sent = ''
    if (button.dataset.busy) { button.dataset.label = button.textContent; button.textContent = button.dataset.busy }
  })
})

// Stock: Save is ready only after a change
on('form[data-stock]', 'input', (form) => { form.lastElementChild.disabled = form.stock.value === form.stock.defaultValue })
all('form[data-stock]').forEach((form) => { form.lastElementChild.disabled = true })

// Subcategories follow the chosen category
all('select[data-follows]').forEach((child) => {
  const parent = document.getElementById(child.dataset.follows)
  const options = all('option[data-parent]', child)
  const update = () => {
    const chosen = child.value
    options.forEach((option) => (option.dataset.parent === parent.value ? child.append(option) : option.remove()))
    child.value = options.some((o) => o.value === chosen && o.isConnected) ? chosen : ''
  }
  parent.addEventListener('change', update)
  update()
})

// The web address follows the name of a new product, until someone types their own
all('input[data-slug-from]').forEach((slug) => {
  const tidy = (text) => text.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9\s_-]/g, '').trim().replace(/[-\s]+/g, '-').slice(0, 60).replace(/^-+|-+$/g, '')
  const name = document.getElementById(slug.dataset.slugFrom)
  let own = 'saved' in slug.dataset || (slug.value && slug.value !== tidy(name.value))
  name.addEventListener('input', () => { if (!own) slug.value = tidy(name.value) })
  slug.addEventListener('input', () => { own = slug.value !== '' })
  slug.addEventListener('change', () => { slug.value = tidy(slug.value) })
})

// Search results: the preview shows what Google may show, and counts letters
all('[data-seo]').forEach((box) => {
  const by = (id) => document.getElementById(id)
  const [name, slug, title, description, text, summary] = [box.dataset.name, 'id_slug', 'id_seo_title', 'id_seo_description', box.dataset.text, 'id_summary'].map(by)
  const words = (html) => new DOMParser().parseFromString(html.replace(/<\/(p|h2|h3|li)>/g, ' '), 'text/html').body.textContent.replace(/\s+/g, ' ').trim()
  const cut = (value, length) => (value.length > length ? `${value.slice(0, length).replace(/\s+\S*$/, '')}…` : value)
  const show = (part, value) => { box.querySelector(`[data-show-${part}]`).textContent = value }
  const update = () => {
    show('title', cut(`${title.value.trim() || name.value.trim() || 'Title'} | SkandaMart`, 62))
    show('address', slug.value || '…')
    show('text', cut(description.value.trim() || summary?.value.trim() || words(text.value) || 'A short description shows here.', 158))
    show('title-count', `${title.value.length} of about 50 letters`)
    show('text-count', `${description.value.length} of about 155 letters`)
  }
  ;[name, slug, title, description, text, summary].forEach((el) => el?.addEventListener('input', () => setTimeout(update)))
  update()
})

// Show chosen photos before they are uploaded
all('[data-photo]').forEach((box) => {
  const input = box.querySelector('input[type=file]')
  const preview = box.querySelector('[data-preview]')
  input.addEventListener('change', () => {
    if (!input.files.length) return
    preview.replaceChildren(...[...input.files].map((file) => Object.assign(new Image(), { src: URL.createObjectURL(file), alt: file.name, className: input.multiple ? 'size-20 rounded-xl bg-lilac object-contain' : 'size-full object-contain' })))
  })
})

on('[data-show-password]', 'click', (button) => {
  const input = button.parentElement.querySelector('input')
  const visible = input.type === 'password'
  input.type = visible ? 'text' : 'password'
  button.textContent = visible ? 'Hide' : 'Show'
  button.setAttribute('aria-pressed', visible)
})

all('[data-wait]').forEach((button) => {
  let left = Number(button.dataset.wait)
  const label = button.textContent
  const tick = () => {
    button.disabled = left > 0
    button.textContent = left > 0 ? `${label} in ${left} s` : label
    if (left-- > 0) setTimeout(tick, 1000)
  }
  tick()
})

on('[data-print]', 'click', () => window.print())
setTimeout(() => document.querySelector('[data-toast]')?.replaceChildren(), 4000)
