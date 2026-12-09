// Runs before first paint (loaded in <head>) so there is no light/dark flash.
// Kept as a separate file because the Content-Security-Policy blocks inline scripts.
(function () {
  var t = 'system'
  try { t = localStorage.getItem('hrms-theme') || 'system' } catch (e) {}
  var dark = t === 'dark' || (t === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light')
})()
