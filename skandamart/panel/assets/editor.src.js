// Source of static/panel/editor.js. After changing it, build it with the command in the README.
// The text editor for product descriptions and blog posts. It turns every textarea[data-editor] into an
// editor and keeps the textarea filled, so the form is sent as usual. The server cleans the HTML again.
import { Editor } from '@tiptap/core'
import Image from '@tiptap/extension-image'
import { CharacterCount, Placeholder } from '@tiptap/extensions'
import StarterKit from '@tiptap/starter-kit'

const MAX_FILE = 8 * 1024 * 1024

document.querySelectorAll('textarea[data-editor]').forEach((source) => {
  const box = source.closest('[data-editor-box]')
  const find = (name) => box.querySelector(`[data-${name}]`)
  const status = find('editor-status')
  const linkDialog = document.getElementById('editor-link')
  const pictureDialog = document.getElementById('editor-picture')
  const count = find('editor-count')

  const editor = new Editor({
    element: find('editor-text'),
    content: source.value,
    extensions: [
      StarterKit.configure({
        heading: { levels: [2, 3] }, code: false, codeBlock: false, strike: false, underline: false,
        link: { openOnClick: false, defaultProtocol: 'https', protocols: ['mailto', 'tel'], HTMLAttributes: { target: null, rel: null, class: null } },
      }),
      // Only pictures uploaded here, which catalog/richtext.py checks too. Ones pasted from another website would break when that site changes.
      Image.extend({ parseHTML: () => [{ tag: 'img[src]', getAttrs: (el) => (/\/content\/[0-9a-f]{32}\.webp$/.test(el.getAttribute('src')) ? null : false) }] }),
      Placeholder.configure({ placeholder: source.placeholder }),
      CharacterCount,
    ],
    editorProps: {
      attributes: { class: 'rich min-h-60 px-4 py-4 focus:outline-none sm:px-5', role: 'textbox', 'aria-multiline': 'true', 'aria-labelledby': `${source.id}_label` },
      // The page's title is its only h1, so pasted titles become headings.
      transformPastedHTML: (html) => html.replace(/<(\/?)h1\b/gi, '<$1h2').replace(/<(\/?)h[4-6]\b/gi, '<$1h3'),
      handlePaste: (_, event) => takeFiles(event, event.clipboardData),
      handleDrop: (_, event) => takeFiles(event, event.dataTransfer),
    },
    onUpdate: save,
    onTransaction: showState,
  })
  source.hidden = true
  box.dataset.ready = ''

  function save() {
    source.value = editor.isEmpty ? '' : editor.getHTML()
    source.dispatchEvent(new Event('input', { bubbles: true }))
  }

  // --- Toolbar ---
  const run = {
    text: (c) => c.setParagraph(), h2: (c) => c.toggleHeading({ level: 2 }), h3: (c) => c.toggleHeading({ level: 3 }),
    bold: (c) => c.toggleBold(), italic: (c) => c.toggleItalic(), bullets: (c) => c.toggleBulletList(), numbers: (c) => c.toggleOrderedList(),
    quote: (c) => c.toggleBlockquote(), line: (c) => c.setHorizontalRule(), undo: (c) => c.undo(), redo: (c) => c.redo(),
  }
  const active = {
    text: () => editor.isActive('paragraph') && !editor.isActive('bulletList') && !editor.isActive('orderedList') && !editor.isActive('blockquote'), h2: () => editor.isActive('heading', { level: 2 }), h3: () => editor.isActive('heading', { level: 3 }),
    bold: () => editor.isActive('bold'), italic: () => editor.isActive('italic'), bullets: () => editor.isActive('bulletList'), numbers: () => editor.isActive('orderedList'), quote: () => editor.isActive('blockquote'), link: () => editor.isActive('link'),
  }
  const buttons = [...box.querySelectorAll('[data-do]')]
  buttons.forEach((button) => {
    const name = button.dataset.do
    button.addEventListener('mousedown', (event) => event.preventDefault()) // keeps the chosen text chosen
    button.addEventListener('click', () => {
      if (name === 'link') openLink()
      else if (name === 'picture') openPicture()
      else run[name](editor.chain().focus()).run()
    })
  })
  function showState() {
    if (!editor.view) return
    for (const button of buttons) {
      const name = button.dataset.do
      if (active[name]) button.setAttribute('aria-pressed', active[name]())
      if (name === 'undo' || name === 'redo') button.disabled = !editor.can()[name]()
    }
    const words = editor.storage.characterCount.words()
    count.textContent = `${words.toLocaleString('en-IN')} ${words === 1 ? 'word' : 'words'}`
  }

  // --- Links ---
  function openLink() {
    if (editor.isActive('link')) editor.chain().focus().extendMarkRange('link').run()
    const form = linkDialog.querySelector('form')
    const { from, to, empty } = editor.state.selection
    form.elements.address.value = editor.getAttributes('link').href ?? ''
    form.elements.words.value = editor.state.doc.textBetween(from, to, ' ')
    form.elements.words.closest('label').hidden = !empty
    linkDialog.querySelector('[data-remove]').hidden = !editor.isActive('link')
    linkDialog.querySelector('[data-error]').textContent = ''
    linkDialog.querySelector('[data-remove]').onclick = () => { linkDialog.close(); editor.chain().focus().extendMarkRange('link').unsetLink().run() }
    form.onsubmit = (event) => {
      event.preventDefault()
      event.stopPropagation()
      let href = form.elements.address.value.trim()
      if (/^[^\s@/]+@[^\s@/]+\.[^\s@/]+$/.test(href)) href = `mailto:${href}`
      else if (!/^(https?:\/\/|\/|mailto:|tel:)/i.test(href)) href = href && `https://${href}`
      if (!href || /\s/.test(href)) { linkDialog.querySelector('[data-error]').textContent = 'Enter a web address, such as https://www.example.in/page'; return }
      linkDialog.close()
      const chain = editor.chain().focus()
      if (empty) chain.insertContent({ type: 'text', text: form.elements.words.value.trim() || href, marks: [{ type: 'link', attrs: { href } }] }).unsetMark('link').run()
      else chain.setLink({ href }).run()
    }
    linkDialog.showModal()
  }

  // --- Pictures ---
  let file
  function openPicture(chosen) {
    const form = pictureDialog.querySelector('form')
    const error = pictureDialog.querySelector('[data-error]')
    const preview = pictureDialog.querySelector('[data-preview]')
    const input = form.elements.file
    const show = (picked) => {
      file = picked
      error.textContent = ''
      preview.replaceChildren(...(file ? [Object.assign(new window.Image(), { src: URL.createObjectURL(file), alt: '', className: 'max-h-56 rounded-xl' })] : []))
    }
    form.reset()
    show(chosen)
    form.elements.alt.oninput = () => { error.textContent = '' }
    input.onchange = () => input.files[0] && show(input.files[0])
    form.onsubmit = async (event) => {
      event.preventDefault()
      event.stopPropagation()
      const alt = form.elements.alt.value.trim()
      if (!file) { error.textContent = 'Choose a picture.'; return }
      if (file.size > MAX_FILE) { error.textContent = 'Choose a picture under 8 MB.'; return }
      if (!alt) { error.textContent = 'Describe the picture in a few words.'; form.elements.alt.focus(); return }
      const button = form.querySelector('[data-insert]')
      button.disabled = true
      button.textContent = 'Uploading…'
      try {
        const body = new FormData()
        body.append('picture', file)
        const response = await fetch(source.dataset.upload, { method: 'POST', body, headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value } })
        const data = response.redirected ? { error: 'You’re logged out. Copy your text, then log in again.' } : await response.json().catch(() => ({ error: 'That didn’t work. Please try again.' }))
        if (data.error) throw new Error(data.error)
        pictureDialog.close()
        editor.chain().focus().setImage({ ...data, alt }).run()
        status.textContent = 'Picture added'
      } catch (problem) {
        error.textContent = problem instanceof TypeError ? 'You seem to be offline. Please try again.' : problem.message
      }
      button.disabled = false
      button.textContent = 'Add picture'
    }
    pictureDialog.showModal()
  }
  function takeFiles(event, data) {
    const picture = [...(data?.files ?? [])].find((f) => /^image\/(jpeg|png|webp)$/.test(f.type))
    if (!picture || data.types?.includes('text/html')) return false
    event.preventDefault()
    openPicture(picture)
    return true
  }
  showState()
})

// Long texts should not be lost to a wrong click
document.querySelectorAll('form[data-guard]').forEach((form) => {
  let changed = false
  form.addEventListener('input', () => { changed = true })
  form.addEventListener('submit', () => { changed = false })
  window.addEventListener('beforeunload', (event) => { if (changed) event.preventDefault() })
})
