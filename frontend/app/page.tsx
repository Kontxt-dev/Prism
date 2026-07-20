import { redirect } from "next/navigation";

/** Product app entry — marketing landing lives in the separate `web` repo. */
export default function Home() {
  redirect("/login");
}
