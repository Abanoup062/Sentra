import { createClient } from "@supabase/supabase-js";

// No hardcoded fallback project: the previous default pointed at the original
// repo owner's Supabase, so a missing .env silently connected the app to
// someone else's backend. With env vars missing, createClient now fails loudly.
const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "";
const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ?? "";

export const supabase = createClient(supabaseUrl, supabaseAnonKey);
