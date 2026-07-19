import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// While Kontxt is in private development, auth flows are not exposed publicly.
// Redirect any attempt to reach them to the waitlist.
export function middleware(request: NextRequest) {
  return NextResponse.redirect(new URL("/waitlist", request.url));
}

export const config = {
  matcher: ["/login", "/signup"],
};
