// API reference (development only). Sign in with POST /auth/login, then paste the access_token under "Authorize".
window.addEventListener('DOMContentLoaded', () => {
  window.SwaggerUIBundle({
    url: '/openapi.json', dom_id: '#swagger-ui', deepLinking: true, displayRequestDuration: true,
    persistAuthorization: false, docExpansion: 'none', validatorUrl: null,
  })
})
