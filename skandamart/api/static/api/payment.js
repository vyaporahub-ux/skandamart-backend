const page = document.querySelector('main')
const message = document.getElementById('message')
const back = document.getElementById('back')

if (page.dataset.return) window.location.href = page.dataset.return

if ('pay' in page.dataset) {
  const options = JSON.parse(document.getElementById('options').textContent)
  const say = (text) => { message.textContent = text }

  async function confirm(result) {
    say('Confirming your payment…')
    const body = new FormData()
    for (const [name, value] of Object.entries(result)) body.append(name, value)
    body.append('csrfmiddlewaretoken', document.querySelector('[name=csrfmiddlewaretoken]').value)
    try {
      const response = await fetch(page.dataset.done, { method: 'POST', body })
      const data = await response.json()
      if (!response.ok) throw new Error(data.error)
      say('Paid. Taking you back to the app…')
      document.getElementById('pay').hidden = true
      back.href = page.dataset.paid
      window.location.href = page.dataset.paid
    } catch (error) {
      say(error.message || 'We’re still checking your payment. It will show in your orders soon.')
    }
  }

  const open = () => {
    if (!window.Razorpay) return say('The payment window didn’t load. Check your connection and try again.')
    say('')
    new window.Razorpay({ ...options, handler: confirm, modal: { ondismiss: () => say('Payment not finished. You can try again.') } }).open()
  }
  document.getElementById('pay').addEventListener('click', open)
  if (!('failed' in page.dataset)) open()
}
