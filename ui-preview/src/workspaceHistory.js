// A single popstate listener ensures an open draft always decides before the
// shell replaces its page. Window listener registration order varies by browser.
let routeHandler, draftHandler

function navigate(event) {
  const handle = draftHandler || routeHandler
  if (handle) handle(event)
}

export function onWorkspaceHistory(handler, {draft = false} = {}) {
  if (draft) draftHandler = handler
  else routeHandler = handler
  window.addEventListener('popstate', navigate)
  return () => {
    if (draftHandler === handler) draftHandler = undefined
    if (routeHandler === handler) routeHandler = undefined
    if (!draftHandler && !routeHandler) window.removeEventListener('popstate', navigate)
  }
}
