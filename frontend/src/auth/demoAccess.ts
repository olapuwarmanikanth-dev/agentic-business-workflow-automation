/** `?password=1` on the sign-in page shows the email and password form (for the owner). */
export function wantsPassword(): boolean {
  return new URLSearchParams(window.location.search).get("password") === "1";
}

/** Retry while the server is still waking up (no answer or a 5xx), for about a minute. */
export function shouldRetry(status: number, attempt: number): boolean {
  return (status === 0 || status >= 500) && attempt < 16;
}
