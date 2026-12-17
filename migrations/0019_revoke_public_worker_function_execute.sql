-- Remove Supabase default EXECUTE grants from public-facing roles.
-- These worker SECURITY DEFINER entry points are callable only through the
-- restricted worker runtime database role. Identity is still checked in SQL.
REVOKE ALL ON FUNCTION public.foundry_claim_gazette_job(integer)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.foundry_heartbeat_gazette_job(text, integer)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.foundry_transition_gazette_job(text,text,text,text,jsonb,jsonb,jsonb,jsonb,jsonb)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.foundry_begin_gazette_stage_effect(text,text,text,text,text,text,text,jsonb,integer)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.foundry_heartbeat_gazette_stage_effect(text,text,text,text,integer)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.foundry_complete_gazette_stage_effect(text,text,text,text,jsonb)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.foundry_quarantine_gazette_stage_effect(text,text,text,text,text)
    FROM PUBLIC, anon, authenticated, service_role;

GRANT EXECUTE ON FUNCTION public.foundry_claim_gazette_job(integer) TO foundry_runtime;
GRANT EXECUTE ON FUNCTION public.foundry_heartbeat_gazette_job(text, integer) TO foundry_runtime;
GRANT EXECUTE ON FUNCTION public.foundry_transition_gazette_job(text,text,text,text,jsonb,jsonb,jsonb,jsonb,jsonb) TO foundry_runtime;
GRANT EXECUTE ON FUNCTION public.foundry_begin_gazette_stage_effect(text,text,text,text,text,text,text,jsonb,integer) TO foundry_runtime;
GRANT EXECUTE ON FUNCTION public.foundry_heartbeat_gazette_stage_effect(text,text,text,text,integer) TO foundry_runtime;
GRANT EXECUTE ON FUNCTION public.foundry_complete_gazette_stage_effect(text,text,text,text,jsonb) TO foundry_runtime;
GRANT EXECUTE ON FUNCTION public.foundry_quarantine_gazette_stage_effect(text,text,text,text,text) TO foundry_runtime;
