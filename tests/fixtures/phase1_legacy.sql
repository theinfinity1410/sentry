-- Frozen pre-runtime storage layout and one historical payload.
CREATE TABLE events (trace_id VARCHAR NOT NULL, seq INTEGER NOT NULL,
    kind VARCHAR NOT NULL, ts VARCHAR NOT NULL, payload JSON NOT NULL,
    PRIMARY KEY (trace_id, seq));
INSERT INTO events VALUES ('00000000-0000-4000-8000-000000000001', 0,
    'model_message', '2026-01-01T00:00:00Z',
    '{"trace_id":"00000000-0000-4000-8000-000000000001","seq":0,"kind":"model_message","ts":"2026-01-01T00:00:00Z","msg_id":"00000000-0000-4000-8000-000000000002","response_id":"fixture","role":"assistant","content":"legacy","model_id":"fixture"}');
