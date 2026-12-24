// The map on an order, and the trip planner on the Deliveries page.
/* global L */
const token = () => document.querySelector('[name=csrfmiddlewaretoken]')?.value ?? ''
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches

function newMap(box, tiles) {
  const map = L.map(box, { zoomAnimation: !reducedMotion, fadeAnimation: !reducedMotion, scrollWheelZoom: false }).setView([20.6, 78.9], 4)
  map.on('focus', () => map.scrollWheelZoom.enable()).on('blur', () => map.scrollWheelZoom.disable())
  // The map service only answers pages that say where they are.
  L.tileLayer(tiles, { maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin', attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>' }).addTo(map)
  map.attributionControl.setPrefix(false)
  return map
}
const pin = (text, look = '') => L.divIcon({ className: '', html: `<span class="stop-number on-map ${look}">${text}</span>`, iconSize: [34, 34], iconAnchor: [17, 17] })
const directions = (to, from) => `https://www.google.com/maps/dir/?${new URLSearchParams({ api: 1, travelmode: 'driving', ...(from && { origin: from }), destination: to })}`

/** Kilometres in a straight line. */
function km(a, b) {
  const rad = Math.PI / 180
  const h = Math.sin((b[0] - a[0]) * rad / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin((b[1] - a[1]) * rad / 2) ** 2
  return 12742 * Math.asin(Math.min(1, Math.sqrt(h)))
}
const far = (d) => d < 1 ? `${Math.max(10, Math.round(d * 100) * 10)} m` : `${d < 10 ? d.toFixed(1) : Math.round(d)} km`

async function askArea(url, pincode) {
  try {
    const answer = await fetch(url, { method: 'POST', headers: { 'X-CSRFToken': token() }, body: new URLSearchParams({ pincode }) })
    return answer.ok ? (await answer.json()).place : null
  } catch {
    return null
  }
}

// --- One order ---
const single = document.querySelector('[data-order-map]')
if (single) {
  const { lat, lng, pin: pincode, tiles, area } = single.dataset
  const map = newMap(single, tiles)
  const form = document.getElementById('place-form')
  const save = form.querySelector('[data-save]')
  let marker = null
  const show = (place, look, zoom) => {
    marker?.remove()
    marker = L.marker(place, { icon: pin('', look), keyboard: false }).addTo(map)
    map.setView(place, zoom)
  }
  if (lat) show([+lat, +lng], '', 16)
  else askArea(area, pincode).then((place) => {
    const note = document.querySelector('[data-place-note]')
    if (place && !save.dataset.ready) show(place, 'rough', 13)
    note.textContent = place ? 'The customer didn’t share a location. The map shows only the PIN code area.' : 'The customer didn’t share a location, and this PIN code isn’t on the map.'
  })
  // Tapping the map chooses the exact place. It is saved only with the button.
  map.on('click', ({ latlng }) => {
    marker?.remove()
    marker = L.marker(latlng, { icon: pin('', 'new'), keyboard: false }).addTo(map)
    form.elements.latitude.value = latlng.lat.toFixed(6)
    form.elements.longitude.value = latlng.wrap().lng.toFixed(6)
    save.dataset.ready = 'yes'
    save.hidden = false
  })
}

// --- The trip ---
const trip = document.querySelector('[data-trip]')
if (trip) {
  const find = (selector) => trip.querySelector(selector)
  const list = find('[data-stops]')
  const startText = find('[data-start-text]')
  const pick = find('[data-pick]')
  const locate = find('[data-locate]')
  const map = newMap(find('[data-map]'), trip.dataset.tiles)
  const layer = L.layerGroup().addTo(map)
  const stops = [...list.children].map((el, i) => {
    const d = el.dataset
    return { el, i, number: d.stop, status: d.status, pin: d.pin, collect: +d.collect, to: d.to, exact: 'exact' in d, at: d.lat ? [+d.lat, +d.lng] : null, name: el.querySelector('[data-name]').textContent }
  })
  let start = null // { at, mine }: mine means the phone's own location
  let fitted = ''

  /** Always goes to the nearest stop that is left, then swaps parts around as long as that makes the trip shorter. */
  function shortest(all, from) {
    const left = [...all]
    const way = []
    let here = from
    while (left.length) {
      left.sort((a, b) => km(here, a.at) - km(here, b.at))
      way.push(left.shift())
      here = way.at(-1).at
    }
    for (let better = true, turn = 0; better && turn < 60; turn++) {
      better = false
      for (let i = 0; i < way.length - 1; i++) {
        for (let j = i + 1; j < way.length; j++) {
          const before = i ? way[i - 1].at : from
          const after = way[j + 1]?.at
          const now = km(before, way[i].at) + (after ? km(way[j].at, after) : 0)
          const then = km(before, way[j].at) + (after ? km(way[i].at, after) : 0)
          if (then < now - 1e-9) {
            way.splice(i, j - i + 1, ...way.slice(i, j + 1).reverse())
            better = true
          }
        }
      }
    }
    return way
  }

  function draw() {
    const by = find('[name=by]:checked').value
    const shown = new Set([...trip.querySelectorAll('[name=status]:checked')].map((box) => box.value))
    const taken = stops.filter((s) => (s.el.hidden = !shown.has(s.status), !s.el.hidden) && s.el.querySelector('[data-take]').checked)
    const placed = taken.filter((s) => s.at)
    let way = placed
    if (start) way = by === 'route' ? shortest(placed, start.at) : [...placed].sort((a, b) => km(start.at, a.at) - km(start.at, b.at) || a.i - b.i)
    const rest = [...taken.filter((s) => !s.at), ...stops.filter((s) => !taken.includes(s))]
    // Only move what has to move, so that the keyboard keeps its place.
    ;[...way, ...rest].forEach((s, i) => { if (list.children[i] !== s.el) list.insertBefore(s.el, list.children[i]) })

    layer.clearLayers()
    let length = 0
    let here = start?.at
    const spots = new Map()
    way.forEach((s, i) => {
      s.el.querySelector('[data-place]').textContent = i + 1
      const step = here ? km(here, s.at) : 0
      length += step
      s.el.querySelector('[data-far]').textContent = !start ? '' : by === 'route' && i ? `About ${far(step)} from stop ${i}` : `About ${far(km(start.at, s.at))} from ${start.mine ? 'you' : 'the start'}`
      here = s.at
      const key = s.at.map((n) => n.toFixed(4)).join()
      spots.set(key, [...(spots.get(key) ?? []), [i + 1, s]])
    })
    for (const s of rest) {
      s.el.querySelector('[data-place]').textContent = '–'
      s.el.querySelector('[data-far]').textContent = ''
    }
    for (const s of stops) s.el.querySelector('[data-go]').href = directions(s.exact ? s.at.join() : s.to)
    if (start && way.length) L.polyline([start.at, ...way.map((s) => s.at)], { color: '#7A3FC0', weight: 3, dashArray: '6 8', interactive: false }).addTo(layer)
    // Orders for the same building share one number tag.
    for (const group of spots.values()) {
      const popup = document.createElement('div')
      for (const [n, s] of group) {
        const link = document.createElement('a')
        link.href = `#${s.number}`
        link.textContent = `${n}. ${s.name}, ${s.number}`
        link.addEventListener('click', (e) => { e.preventDefault(); s.el.scrollIntoView({ block: 'center', behavior: reducedMotion ? 'auto' : 'smooth' }) })
        popup.append(link)
      }
      const names = group.length > 3 ? `${group[0][0]}…${group.at(-1)[0]}` : group.map(([n]) => n).join(', ')
      L.marker(group[0][1].at, { icon: pin(names, group.some(([, s]) => s.exact) ? '' : 'rough'), title: group.map(([n, s]) => `${n}. ${s.name}`).join('\n'), alt: `Stop ${names}` }).bindPopup(popup, { className: 'stop-popup' }).addTo(layer)
    }
    if (start) L.marker(start.at, { icon: pin('', 'start'), title: 'Start', alt: 'Start', zIndexOffset: -1000 }).addTo(layer)

    const all = [...(start ? [start.at] : []), ...way.map((s) => s.at)]
    const now = all.map(String).sort().join('|')
    if (all.length && now !== fitted) {
      fitted = now
      map.fitBounds(all, { padding: [34, 34], maxZoom: 15 })
    }

    find('[data-count]').textContent = taken.length === 1 ? '1 stop' : `${taken.length} stops`
    const cash = taken.reduce((sum, s) => sum + s.collect, 0)
    const facts = [cash && `Collect ₹${cash.toLocaleString('en-IN')} in cash.`, start && way.length && `About ${far(length)} in a straight line, so the roads will be longer.`]
    find('[data-sum]').textContent = facts.filter(Boolean).join(' ')

    // Google Maps takes 10 stops at a time.
    const buttons = []
    const go = start ? [...way, ...taken.filter((s) => !s.at)] : []
    for (let i = 0; i < go.length; i += 10) {
      const part = go.slice(i, i + 10)
      const place = (s) => s.exact ? s.at.join() : s.to
      const url = new URL(directions(place(part.at(-1)), i ? place(go[i - 1]) : start.mine ? null : start.at.join()))
      if (part.length > 1) url.searchParams.set('waypoints', part.slice(0, -1).map(place).join('|'))
      const link = document.createElement('a')
      Object.assign(link, { href: url, target: '_blank', rel: 'noopener noreferrer', className: find('[data-routes]').dataset.look })
      link.textContent = go.length <= 10 ? 'Open the trip in Google Maps' : `Google Maps, stops ${i + 1} to ${i + part.length}`
      buttons.push(link)
    }
    find('[data-routes]').replaceChildren(...buttons)
  }

  function begin(at, mine, text) {
    start = { at, mine }
    startText.textContent = text
    draw()
  }
  function useMine(asked) {
    if (!navigator.geolocation) return (startText.textContent = 'This browser can’t share a location. Choose the start on the map.')
    locate.disabled = true
    if (asked) startText.textContent = 'Finding you…'
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      locate.disabled = false
      const rough = coords.accuracy > 1000 ? ` Your device is only sure within ${far(coords.accuracy / 1000)}, so a phone will do better.` : ''
      begin([coords.latitude, coords.longitude], true, `Starting from where you are now.${rough}`)
    }, (error) => {
      locate.disabled = false
      if (asked) startText.textContent = error.code === 1 ? 'Your browser blocked the location. Allow it in the browser’s site settings, or choose the start on the map.' : 'We couldn’t find you. Try again, or choose the start on the map.'
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 })
  }
  const picking = (on) => { pick.setAttribute('aria-pressed', on); map.getContainer().style.cursor = on ? 'crosshair' : '' }

  locate.addEventListener('click', () => { picking(false); useMine(true) })
  pick.addEventListener('click', () => {
    const on = pick.getAttribute('aria-pressed') !== 'true'
    picking(on)
    if (on) startText.textContent = 'Tap the map where you start.'
  })
  map.on('click', ({ latlng }) => {
    if (pick.getAttribute('aria-pressed') !== 'true') return
    picking(false)
    begin([latlng.lat, latlng.wrap().lng], false, 'Starting from the place you chose.')
  })
  trip.addEventListener('change', draw)
  draw()
  // Someone who allowed it before doesn't have to tap again.
  navigator.permissions?.query({ name: 'geolocation' }).then((p) => { if (p.state === 'granted' && !start) useMine(false) }, () => {})

  // PIN codes that aren't known yet, one after the other.
  ;(async () => {
    for (const pincode of new Set(stops.filter((s) => !s.at).map((s) => s.pin))) {
      const place = await askArea(trip.dataset.area, pincode)
      for (const s of stops.filter((one) => !one.at && one.pin === pincode)) {
        s.at = place
        s.el.querySelector('[data-rough]').textContent = place ? 'The map shows only the PIN code area.' : 'This PIN code isn’t on the map.'
      }
      if (place) draw()
    }
  })()
}
