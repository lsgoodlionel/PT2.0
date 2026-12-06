-- R28 synthetic PostgreSQL outbox only. Not a numbered product migration.
CREATE TABLE actor (id text PRIMARY KEY);
CREATE TABLE challenge (
  actor_id text PRIMARY KEY REFERENCES actor(id), code_hash text NOT NULL,
  generation text NOT NULL, expires_at bigint NOT NULL
);
CREATE TABLE delivery (
  delivery_id text PRIMARY KEY, actor_id text NOT NULL REFERENCES actor(id),
  generation text NOT NULL UNIQUE, code_hash text NOT NULL,
  expires_at bigint NOT NULL, state text NOT NULL
    CHECK (state IN ('queued','leased','accepted','cancelled','expired','failed')),
  attempts integer NOT NULL DEFAULT 0, claim_count integer NOT NULL DEFAULT 0,
  lease_owner text, lease_token bigint NOT NULL DEFAULT 0, lease_until bigint,
  next_retry_at bigint NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX delivery_one_active_per_actor
  ON delivery(actor_id) WHERE state IN ('queued','leased');

CREATE FUNCTION claim_delivery(p_id text, p_worker text, p_now bigint,
  p_lease_seconds integer DEFAULT 30, p_max_claims integer DEFAULT 3)
RETURNS TABLE(status text, token bigint) LANGUAGE plpgsql AS $$
DECLARE d delivery%ROWTYPE; new_token bigint;
BEGIN
  IF p_worker IS NULL OR p_worker = '' OR p_now IS NULL
    OR p_lease_seconds IS NULL OR p_max_claims IS NULL
    OR p_lease_seconds <= 0 OR p_max_claims <= 0 THEN
    RAISE EXCEPTION 'invalid synthetic lease policy';
  END IF;
  SELECT * INTO d FROM delivery WHERE delivery_id = p_id FOR UPDATE;
  IF NOT FOUND OR d.state NOT IN ('queued','leased') THEN
    RETURN QUERY SELECT 'not_queued'::text, NULL::bigint; RETURN;
  END IF;
  IF p_now >= d.expires_at THEN
    UPDATE delivery SET state='expired', lease_owner=NULL, lease_until=NULL
      WHERE delivery_id=p_id;
    RETURN QUERY SELECT 'expired'::text, NULL::bigint; RETURN;
  END IF;
  IF d.state='leased' AND d.lease_until IS NULL THEN
    RETURN QUERY SELECT 'invalid_lease'::text, NULL::bigint; RETURN;
  END IF;
  IF d.state='leased' AND d.lease_until > p_now THEN
    RETURN QUERY SELECT 'busy'::text, NULL::bigint; RETURN;
  END IF;
  IF d.state='queued' AND d.next_retry_at > p_now THEN
    RETURN QUERY SELECT 'retry_wait'::text, NULL::bigint; RETURN;
  END IF;
  IF d.claim_count >= p_max_claims THEN
    UPDATE delivery SET state='failed', lease_owner=NULL, lease_until=NULL
      WHERE delivery_id=p_id;
    RETURN QUERY SELECT 'attempts_exhausted'::text, NULL::bigint; RETURN;
  END IF;
  new_token := d.lease_token + 1;
  UPDATE delivery SET state='leased', lease_owner=p_worker, lease_token=new_token,
    lease_until=p_now+p_lease_seconds, claim_count=claim_count+1
    WHERE delivery_id=p_id;
  RETURN QUERY SELECT 'claimed'::text, new_token; RETURN;
END;
$$;

CREATE FUNCTION acknowledge_delivery(p_id text, p_worker text, p_token bigint,
  p_now bigint, p_fault boolean DEFAULT false)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE d delivery%ROWTYPE;
BEGIN
  IF p_now IS NULL THEN RETURN 'invalid_clock'; END IF;
  SELECT * INTO d FROM delivery WHERE delivery_id=p_id FOR UPDATE;
  IF NOT FOUND OR d.state <> 'leased' OR d.lease_owner IS DISTINCT FROM p_worker
    OR d.lease_token IS DISTINCT FROM p_token THEN
    RETURN 'stale_claim';
  END IF;
  IF p_now >= d.expires_at THEN
    UPDATE delivery SET state='expired', lease_owner=NULL, lease_until=NULL
      WHERE delivery_id=p_id;
    RETURN 'expired';
  END IF;
  IF d.lease_until IS NULL OR d.lease_until <= p_now THEN
    RETURN 'stale_claim';
  END IF;
  INSERT INTO challenge(actor_id,code_hash,generation,expires_at)
    VALUES(d.actor_id,d.code_hash,d.generation,d.expires_at)
    ON CONFLICT(actor_id) DO UPDATE SET
      code_hash=excluded.code_hash,generation=excluded.generation,
      expires_at=excluded.expires_at;
  UPDATE delivery SET state='accepted', lease_owner=NULL, lease_until=NULL
    WHERE delivery_id=p_id;
  IF p_fault THEN RAISE EXCEPTION 'synthetic_ack_fault'; END IF;
  RETURN 'accepted';
END;
$$;

CREATE FUNCTION release_delivery(p_id text, p_worker text, p_token bigint,
  p_now bigint, p_retry_delay integer DEFAULT 0)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE d delivery%ROWTYPE;
BEGIN
  IF p_now IS NULL OR p_retry_delay IS NULL OR p_retry_delay < 0 THEN
    RAISE EXCEPTION 'invalid synthetic retry policy';
  END IF;
  SELECT * INTO d FROM delivery WHERE delivery_id=p_id FOR UPDATE;
  IF NOT FOUND OR d.state <> 'leased' OR d.lease_owner IS DISTINCT FROM p_worker
    OR d.lease_token IS DISTINCT FROM p_token OR d.lease_until IS NULL
    OR d.lease_until <= p_now THEN
    RETURN 'stale_claim';
  END IF;
  UPDATE delivery SET state='queued', lease_owner=NULL, lease_until=NULL,
    next_retry_at=p_now+p_retry_delay, attempts=attempts+1
    WHERE delivery_id=p_id;
  RETURN 'retry';
END;
$$;
