// If the app cannot start (a file did not load, the browser is too old, the server does not answer), this shows a
// message with a Reload button instead of an empty page. A plain script in <head>, before the app: the
// Content-Security-Policy blocks inline scripts. Written so that old browsers can run it too.
(function () {
  var shown = false

  function show() {
    var holder = document.querySelector('#app > [data-boot]') // still there: the app has not drawn anything yet
    if (shown || !holder) return
    shown = true
    var box = document.createElement('div')
    box.className = 'empty'
    box.setAttribute('role', 'alert')
    var title = document.createElement('h1')
    title.className = 'empty-title'
    title.appendChild(document.createTextNode('HR Management System could not start'))
    var text = document.createElement('p')
    text.className = 'empty-desc'
    text.appendChild(document.createTextNode('Reload the page. If this message comes back, check that the server is running, or tell your administrator.'))
    var again = document.createElement('button')
    again.type = 'button'
    again.className = 'btn btn-primary'
    again.appendChild(document.createTextNode('Reload'))
    again.addEventListener('click', function () { window.location.reload() })
    var action = document.createElement('div')
    action.className = 'empty-action'
    action.appendChild(again)
    box.appendChild(title)
    box.appendChild(text)
    box.appendChild(action)
    holder.removeAttribute('role')
    while (holder.firstChild) holder.removeChild(holder.firstChild)
    holder.appendChild(box)
  }

  // A script that did not load (such errors reach the window only while capturing), or an error while starting
  window.addEventListener('error', function (e) {
    var target = e.target
    if (!target || target === window || target.tagName === 'SCRIPT') show()
  }, true)
  // ... or nothing drawn after 15 seconds
  setTimeout(show, 15000)
})()
