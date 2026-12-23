// Live chat in the admin panel. Every page shows how many chats are waiting. The Chats page is the inbox.
{
  const find = (selector, root = document) => root.querySelector(selector)
  const every = (selector) => [...document.querySelectorAll(selector)]
  const page = find('[data-chats]')
  const toast = find('[data-chat-toast]')
  const title = document.title
  let socket, online = false, answered = true, tries = 0, retry, inbox = null

  // --- The connection: stays open, and comes back by itself ---
  const send = (type, data = {}) => {
    if (!online) return false
    socket.send(JSON.stringify({ type, ...data }))
    return true
  }
  const ping = () => send('ping', { active: !document.hidden, chat: inbox?.chat })
  function connect() {
    clearTimeout(retry)
    socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/admin/chats/ws/`)
    const mine = socket
    mine.onmessage = ({ data }) => {
      answered = true
      const event = JSON.parse(data)
      if (event.type === 'ready') { online = true; tries = 0; ping(); inbox?.connected() }
      if ('waiting' in event) showWaiting(event.waiting)
      if (event.type === 'message' && !page && !event.message.fromShop) showToast(event)
      inbox?.[event.type]?.(event)
    }
    mine.onclose = ({ code }) => {
      if (mine !== socket) return
      online = false
      if (code === 4401) return inbox?.status('You’re logged out. Load this page again to log in.')
      inbox?.status('Connection lost. Trying again…')
      retry = setTimeout(connect, Math.min(30000, 1000 * 2 ** tries++) * (0.5 + Math.random() / 2))
    }
  }
  setInterval(() => {
    if (!online) return
    if (!answered) return socket.close()
    answered = false
    ping()
  }, 25000)
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { online ? ping() : tries && connect(); inbox?.read() } })
  window.addEventListener('online', () => { if (!online) connect() })

  function showWaiting(n) {
    every('[data-chat-waiting]').forEach((el) => { el.textContent = n; el.hidden = !n })
    every('[data-chat-alert]').forEach((el) => { el.hidden = !n })
    document.title = n ? `(${n}) ${title}` : title
  }
  let hide
  function showToast({ chat, name, message }) {
    const box = document.createElement('a')
    box.href = `${toast.dataset.inbox}?customer=${chat}`
    box.className = toast.dataset.look
    const who = document.createElement('b')
    who.className = toast.dataset.nameLook
    who.textContent = name ? `${name} sent a message` : 'New message'
    const text = document.createElement('span')
    text.className = 'block truncate'
    text.textContent = message.text
    box.append(who, text)
    toast.replaceChildren(box)
    clearTimeout(hide)
    hide = setTimeout(() => toast.replaceChildren(), 8000)
  }

  // --- The inbox ---
  if (page) inbox = makeInbox()
  function makeInbox() {
    const part = (name) => find(`[data-${name}]`, page)
    const [list, note, scroll, log, line, text, problem, toggle] = ['list', 'list-note', 'scroll', 'messages', 'line', 'text', 'problem', 'toggle'].map(part)
    const when = (iso, options) => new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', ...options })
    const day = (iso) => when(iso, { day: 'numeric', month: 'short', year: 'numeric' })
    const time = (iso) => when(iso, { hour: 'numeric', minute: '2-digit' })
    const phone = (digits) => `+91 ${digits.slice(0, 5)} ${digits.slice(5)}`
    const fill = (name, values) => {
      const item = part(name).content.firstElementChild.cloneNode(true)
      for (const [key, value] of Object.entries(values)) find(`[data-is=${key}]`, item).textContent = value
      return item
    }
    const drafts = new Map() // what was typed for each customer, kept while the page is open
    let show = 'open', limit = 50, timer, typingTimer, typedAt = 0, customer, open = true, here = false, seen = 0
    let messages = [] // { id, ref, text, at, fromShop, by, pending }

    const refresh = () => { clearTimeout(timer); timer = setTimeout(() => send('list', { show, search: part('search').value, limit }), 120) }

    function draw(stay) {
      const fromEnd = scroll.scrollHeight - scroll.scrollTop
      const atEnd = fromEnd - scroll.clientHeight < 80
      let last = ''
      log.replaceChildren(...messages.flatMap((m) => {
        const items = []
        if (day(m.at) !== last) {
          last = day(m.at)
          const heading = part('day').content.firstElementChild.cloneNode()
          heading.textContent = last === day(Date.now()) ? 'Today' : last
          items.push(heading)
        }
        const small = m.pending ? 'Sending…' : [time(m.at), m.fromShop && m.by].filter(Boolean).join(', ')
        items.push(fill(m.fromShop ? 'ours' : 'theirs', { text: m.text, time: small }))
        return items
      }))
      const latest = messages.at(-1)
      part('seen').textContent = latest?.fromShop && latest.id <= seen ? 'Seen' : ''
      if (stay) scroll.scrollTop = scroll.scrollHeight - fromEnd
      else if (atEnd || latest?.pending) scroll.scrollTop = scroll.scrollHeight
    }

    function describe() {
      line.textContent = !customer ? '' : here ? 'On the shop now' : customer.hasEmail ? 'Not on the shop now. Your reply is also emailed to them.' : 'Not on the shop now. They’ll see your reply when they come back.'
      toggle.textContent = open ? 'Close chat' : 'Open again'
      toggle.hidden = !messages.some((m) => m.id)
    }

    const deliver = (m) => send('send', { chat: m.chat, ref: m.ref, text: m.text })

    const box = {
      chat: null,
      status(words) { line.textContent = words; if (!list.children.length) note.textContent = words },
      connected() {
        refresh()
        if (box.chat) send('open', { chat: box.chat })
      },
      choose(id) {
        if (box.chat) drafts.set(box.chat, text.value)
        box.chat = id
        customer = null
        messages = []
        problem.textContent = line.textContent = ''
        page.toggleAttribute('data-chosen', Boolean(id))
        history.replaceState(null, '', id ? `?customer=${id}` : location.pathname)
        list.querySelectorAll('button').forEach((b) => b.setAttribute('aria-current', Number(b.dataset.id) === id))
        if (!id) return
        part('name').textContent = 'Loading…'
        part('phone').textContent = ''
        part('orders').replaceChildren()
        text.value = drafts.get(id) ?? ''
        draw()
        send('open', { chat: id })
      },
      read() {
        if (box.chat && customer && !document.hidden) send('read', { chat: box.chat })
      },
      list({ chats, more }) {
        const focused = document.activeElement?.dataset?.id
        list.replaceChildren(...chats.map((c) => {
          const row = fill('row', { name: c.name || phone(c.phone), time: day(c.at) === day(Date.now()) ? time(c.at) : when(c.at, { day: 'numeric', month: 'short' }), text: (c.fromShop ? 'You: ' : '') + c.text, unread: c.unread || '' })
          const button = row.firstElementChild
          button.dataset.id = c.id
          button.setAttribute('aria-current', c.id === box.chat)
          find('[data-is=unread]', row).hidden = !c.unread
          if (c.unread) {
            find('[data-is=unread]', row).setAttribute('aria-label', `${c.unread} unread`)
            find('[data-is=text]', row).className = 'truncate font-bold text-ink'
          }
          return row
        }))
        if (focused) find(`[data-id="${focused}"]`, list)?.focus()
        note.textContent = chats.length ? '' : part('search').value ? 'No chats match.' : show === 'open' ? 'No open chats. New messages show up here straight away.' : 'No closed chats.'
        note.hidden = chats.length > 0
        part('more-chats').hidden = !more
      },
      thread(event) {
        if (event.chat !== box.chat) return
        const first = !customer
        ;({ customer, open, here, seen } = event)
        const waiting = messages.filter((m) => m.pending && !event.messages.some((x) => x.ref === m.ref))
        messages = [...event.messages, ...waiting]
        part('name').textContent = customer.name || 'No name yet'
        part('name').href = customer.url
        part('phone').textContent = phone(customer.phone)
        part('phone').href = `tel:+91${customer.phone}`
        part('orders').replaceChildren(...customer.orders.flatMap((o) => {
          const link = document.createElement('a')
          link.href = o.url
          link.className = part('phone').className
          link.textContent = `${o.number} ${o.status.toLowerCase()}`
          return [' · ', link]
        }))
        part('older').hidden = !event.more
        draw()
        describe()
        if (first) { scroll.scrollTop = scroll.scrollHeight; if (matchMedia('(min-width: 64rem)').matches) text.focus() }
        waiting.forEach(deliver)
        box.read()
      },
      older({ chat, messages: earlier, more }) {
        if (chat !== box.chat) return
        messages = [...earlier.filter((m) => !messages.some((x) => x.id === m.id)), ...messages]
        part('older').hidden = !more
        draw(true)
      },
      message({ chat, message }) {
        refresh()
        if (chat !== box.chat) return
        const sent = messages.findIndex((m) => m.ref === message.ref)
        if (sent < 0) messages.push(message)
        else messages[sent] = message
        messages = [...messages.filter((m) => m.id).sort((a, b) => a.id - b.id), ...messages.filter((m) => !m.id)]
        open = true
        draw()
        describe()
        if (!message.fromShop) box.read()
      },
      seen({ chat, upTo }) { if (chat === box.chat) { seen = Math.max(seen, upTo); draw() } },
      changed({ chat, open: now }) {
        refresh()
        if (chat === box.chat && now !== undefined) { open = now; describe() }
      },
      typing({ chat }) {
        if (chat !== box.chat || !customer) return
        line.textContent = `${customer.name || 'The customer'} is typing…`
        clearTimeout(typingTimer)
        typingTimer = setTimeout(describe, 3000)
      },
      pong({ chat, here: now }) { if (chat === box.chat && now !== here) { here = now; describe() } },
      problem({ ref, text: words }) {
        problem.textContent = words
        const failed = messages.find((m) => m.ref === ref && m.pending)
        if (failed) {
          messages = messages.filter((m) => m !== failed)
          text.value ||= failed.text // so that nothing has to be typed again
          draw()
        } else if (!customer) part('name').textContent = 'Not found'
      },
    }

    list.addEventListener('click', (event) => { const row = event.target.closest('button'); if (row) box.choose(Number(row.dataset.id)) })
    part('leave').addEventListener('click', () => { const id = box.chat; box.choose(null); find(`[data-id="${id}"]`, list)?.focus() })
    part('older').addEventListener('click', () => send('older', { chat: box.chat, before: messages.find((m) => m.id).id }))
    part('more-chats').addEventListener('click', () => { limit += 50; refresh() })
    part('search').addEventListener('input', () => { limit = 50; clearTimeout(timer); timer = setTimeout(refresh, 200) })
    page.querySelectorAll('[data-show]').forEach((button) => button.addEventListener('click', () => {
      show = button.dataset.show
      limit = 50
      page.querySelectorAll('[data-show]').forEach((b) => b.setAttribute('aria-pressed', b === button))
      refresh()
    }))
    toggle.addEventListener('click', () => send(open ? 'close' : 'reopen', { chat: box.chat }))
    text.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); part('write').requestSubmit() }
    })
    text.addEventListener('input', () => {
      problem.textContent = ''
      if (text.value.trim() && Date.now() - typedAt > 2000) { typedAt = Date.now(); send('typing', { chat: box.chat }) }
    })
    part('write').addEventListener('submit', (event) => {
      event.preventDefault()
      event.stopPropagation() // panel.js locks buttons after a normal form is sent
      const words = text.value.trim()
      if (!words || !customer) return
      const message = { chat: box.chat, ref: Array.from(crypto.getRandomValues(new Uint8Array(12)), (n) => n.toString(16).padStart(2, '0')).join(''), text: words, at: new Date().toISOString(), fromShop: true, pending: true }
      messages.push(message)
      text.value = problem.textContent = ''
      typedAt = 0
      draw()
      deliver(message)
      text.focus()
    })
    return box
  }

  const asked = Number(new URLSearchParams(location.search).get('customer'))
  if (inbox && asked) inbox.choose(asked)
  connect()
}
