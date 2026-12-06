def generation_error_message(exc: Exception) -> str:
    causes=[]; current=exc
    while current is not None and current not in causes:
        causes.append(current); current=current.__cause__ or current.__context__
    statuses={getattr(item,"status_code",None) or getattr(item,"code",None) for item in causes}
    if 429 in statuses: return "Gemini rate limit reached. Wait a moment and retry."
    if 401 in statuses or 403 in statuses: return "Gemini rejected your personal API key. Check or replace it in Gemini key settings."
    if any(status in statuses for status in (500, 502, 503, 504)):
        return "Gemini is temporarily overloaded. PPT AI tried the configured models; wait a minute and retry."
    names=" ".join(type(item).__name__.lower() for item in causes)
    details=" ".join(str(item).lower() for item in causes)
    if any(marker in names or marker in details for marker in ("connecterror", "connecttimeout", "connectionerror", "networkerror", "getaddrinfo", "name resolution", "dns resolution", "nodename nor servname")):
        return "Could not connect to Gemini (network or DNS failure). Check the backend computer's internet/DNS connection, then retry."
    if "timeout" in names: return "Gemini or a configured provider timed out. Retry the job."
    return f"Generation failed ({type(exc).__name__}). Check provider configuration and selected documents, then retry."
