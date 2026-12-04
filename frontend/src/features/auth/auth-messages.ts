import type { ErrorCode } from "@/api/types";

export type AuthMode = "sign-in" | "sign-up";

/** Form copy for an auth failure, keyed by the API's error code (null when the request never landed). */
export function authErrorMessage(mode: AuthMode, code: ErrorCode | null): string {
  switch (code) {
    case "invalid_credentials":
      return "Email or password is wrong";
    case "email_taken":
      return "An account with that email already exists";
    case "invalid_request":
      return mode === "sign-up"
        ? "Use a valid email and a password of at least 8 characters"
        : "Enter a valid email and your password";
    case "forbidden":
      return "This request was blocked. Reload the page and try again";
    default:
      return "Something went wrong. Try again in a moment";
  }
}
