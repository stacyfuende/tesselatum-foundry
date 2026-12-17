-- PostgreSQL only permits an ACL revocation by the original grantor (or
-- a role acting with that grantor's privileges). The functions are owned by
-- foundry_worker_function_owner, so perform the revocations as that owner.
GRANT foundry_worker_function_owner TO postgres;
SET ROLE foundry_worker_function_owner;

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

RESET ROLE;
REVOKE foundry_worker_function_owner FROM postgres;
