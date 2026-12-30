import type { MetadataRoute } from "next";

import { publicUrl } from "@/lib/server/env";

export const dynamic = "force-dynamic";

export default function sitemap(): MetadataRoute.Sitemap {
  return [{ url: new URL("/", `${publicUrl()}/`).toString() }];
}