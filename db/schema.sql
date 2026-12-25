CREATE TABLE people (
    name text PRIMARY KEY,
    role text NOT NULL CHECK (role IN ('passenger', 'manager'))
);

CREATE TABLE flights (
    id          int PRIMARY KEY,
    number      text NOT NULL,
    origin      text NOT NULL,
    destination text NOT NULL,
    departs_at  timestamptz NOT NULL,
    arrives_at  timestamptz NOT NULL,
    fare        int NOT NULL,
    seats_left  int NOT NULL CHECK (seats_left >= 0),
    status      text NOT NULL DEFAULT 'scheduled'
);

CREATE TABLE bookings (
    pnr       text PRIMARY KEY,
    passenger text NOT NULL REFERENCES people(name),
    flight_id int  NOT NULL REFERENCES flights(id),
    paid      int  NOT NULL,
    status    text NOT NULL CHECK (status IN ('confirmed', 'cancelled', 'refunded')),
    last_key  text
);

CREATE TABLE refunds (
    id          serial PRIMARY KEY,
    key         text NOT NULL UNIQUE,
    pnr         text NOT NULL REFERENCES bookings(pnr),
    amount      int  NOT NULL CHECK (amount > 0),
    asked_by    text NOT NULL,
    approved_by text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE rules (
    title  text PRIMARY KEY,
    body   text NOT NULL,
    source text NOT NULL,
    search tsvector GENERATED ALWAYS AS (to_tsvector('english', title || ' ' || body)) STORED
);

-- one row per conversation: who owns it and which worker is alive on it
CREATE TABLE runs (
    thread_id   text PRIMARY KEY,
    owner       text NOT NULL,
    message     text NOT NULL,
    message_id  text NOT NULL,
    status      text NOT NULL,
    attempts    int  NOT NULL DEFAULT 1,
    lease_until timestamptz NOT NULL
);

-- every time the agent stops for a person
CREATE TABLE waits (
    id          text PRIMARY KEY,
    thread_id   text NOT NULL REFERENCES runs(thread_id),
    owner       text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('choice', 'approval')),
    question    jsonb NOT NULL,
    answer      jsonb,
    answered_by text,
    created_at  timestamptz NOT NULL DEFAULT now()
);
