import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

export function middleware(request: NextRequest) {
  return NextResponse.redirect(new URL("/waitlist", request.url));
}

export const config = {
  matcher: ["/login", "/signup"],
};
