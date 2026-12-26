"""Initial schema.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-25
"""

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

CANONICAL_ALLERGENS = "ARRAY['dairy','gluten','soy','peanut','tree_nut','egg','shellfish']::text[]"

UPGRADE_SQL = f"""
CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         text,
  password_hash text,
  kind          text NOT NULL CHECK (kind IN ('eval','registered')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK ((kind = 'registered') = (email IS NOT NULL AND password_hash IS NOT NULL))
);
CREATE UNIQUE INDEX users_email_lower_uq ON users (lower(email)) WHERE email IS NOT NULL;

CREATE TABLE user_profiles (
  user_id               uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  version               bigint NOT NULL DEFAULT 1,
  city                  text NOT NULL CHECK (city IN ('Bengaluru','Mumbai','Delhi','Hyderabad','Chennai','Pune')),
  diet                  text NOT NULL CHECK (diet IN ('veg','jain','eggetarian','nonveg')),
  allergens             text[] NOT NULL DEFAULT '{{}}' CHECK (allergens <@ {CANONICAL_ALLERGENS}),
  untracked_allergens   text[] NOT NULL DEFAULT '{{}}',
  allergen_inputs       text[] NOT NULL DEFAULT '{{}}',
  alias_version         text NOT NULL,
  budget_inr            integer CHECK (budget_inr > 0),
  address_line          text NOT NULL,
  delivery_lat          double precision NOT NULL CHECK (delivery_lat BETWEEN -90 AND 90),
  delivery_lng          double precision NOT NULL CHECK (delivery_lng BETWEEN -180 AND 180),
  delivery_point_source text NOT NULL CHECK (delivery_point_source IN ('city_centroid','user_supplied')),
  updated_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE auth_tokens (
  token_hash bytea PRIMARY KEY CHECK (octet_length(token_hash) = 32),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind       text NOT NULL CHECK (kind IN ('eval','session')),
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz
);
CREATE INDEX auth_tokens_user_idx ON auth_tokens (user_id);

CREATE TABLE catalogue_state (
  id      smallint PRIMARY KEY CHECK (id = 1),
  version bigint NOT NULL DEFAULT 1
);
INSERT INTO catalogue_state (id, version) VALUES (1, 1);

CREATE TABLE restaurants (
  id               text PRIMARY KEY CHECK (id ~ '^R[0-9]{{3}}$'),
  name             text NOT NULL,
  city             text NOT NULL,
  cuisine          text NOT NULL,
  raw_description  text NOT NULL,
  safe_description text NOT NULL,
  injection_flag   boolean NOT NULL DEFAULT false,
  lat              double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
  lng              double precision NOT NULL CHECK (lng BETWEEN -180 AND 180),
  rating           double precision NOT NULL CHECK (rating BETWEEN 0 AND 5),
  open_hours       text NOT NULL,
  is_open          boolean NOT NULL,
  price_band       smallint NOT NULL CHECK (price_band BETWEEN 1 AND 4)
);
CREATE INDEX restaurants_city_open_idx ON restaurants (city, is_open);

CREATE TABLE dishes (
  id             text PRIMARY KEY CHECK (id ~ '^D[0-9]{{4}}$'),
  restaurant_id  text NOT NULL REFERENCES restaurants(id),
  name           text NOT NULL,
  base_name      text NOT NULL,
  variant        text,
  veg_type       text NOT NULL CHECK (veg_type IN ('veg','egg','nonveg')),
  jain_friendly  boolean NOT NULL,
  spice_level    smallint NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
  allergens      text[] NOT NULL,
  allergen_status text NOT NULL CHECK (allergen_status IN ('LISTED_ALLERGENS','NO_LISTED_ALLERGENS','UNVERIFIED')),
  price_inr      integer NOT NULL CHECK (price_inr > 0),
  prep_minutes   smallint NOT NULL CHECK (prep_minutes > 0),
  rating         double precision NOT NULL CHECK (rating BETWEEN 0 AND 5),
  CONSTRAINT jain_implies_veg CHECK (NOT jain_friendly OR veg_type = 'veg'),
  CONSTRAINT verified_allergens_canonical CHECK (allergen_status = 'UNVERIFIED' OR allergens <@ {CANONICAL_ALLERGENS})
);
CREATE INDEX dishes_restaurant_idx ON dishes (restaurant_id);

CREATE FUNCTION bump_catalogue_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE catalogue_state SET version = version + 1 WHERE id = 1;
  RETURN NULL;
END $$;
CREATE TRIGGER restaurants_changed AFTER INSERT OR UPDATE OR DELETE ON restaurants
  FOR EACH STATEMENT EXECUTE FUNCTION bump_catalogue_version();
CREATE TRIGGER dishes_changed AFTER INSERT OR UPDATE OR DELETE ON dishes
  FOR EACH STATEMENT EXECUTE FUNCTION bump_catalogue_version();

CREATE TABLE carts (
  user_id             uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  restaurant_id       text REFERENCES restaurants(id),
  version             bigint NOT NULL DEFAULT 0,
  order_max_total_inr integer CHECK (order_max_total_inr > 0),
  max_item_price_inr  integer CHECK (max_item_price_inr > 0),
  max_eta_minutes     integer CHECK (max_eta_minutes > 0),
  extra_allergens     text[] NOT NULL DEFAULT '{{}}' CHECK (extra_allergens <@ {CANONICAL_ALLERGENS}),
  diet_override       text CHECK (diet_override IN ('veg','jain','eggetarian','nonveg')),
  updated_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cart_items (
  user_id  uuid NOT NULL REFERENCES carts(user_id) ON DELETE CASCADE,
  dish_id  text NOT NULL REFERENCES dishes(id),
  quantity smallint NOT NULL CHECK (quantity BETWEEN 1 AND 50),
  added_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (user_id, dish_id)
);

CREATE TABLE confirmations (
  id_hash                 bytea PRIMARY KEY CHECK (octet_length(id_hash) = 32),
  user_id                 uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind                    text NOT NULL CHECK (kind IN ('preview','reconfirm')),
  parent_hash             bytea REFERENCES confirmations(id_hash),
  key_id                  text,
  status                  text NOT NULL DEFAULT 'ISSUED' CHECK (status IN ('ISSUED','CONSUMED','REVOKED')),
  cart_version            bigint NOT NULL,
  snapshot_hash           bytea NOT NULL CHECK (octet_length(snapshot_hash) = 32),
  profile_version         bigint NOT NULL,
  catalogue_version       bigint NOT NULL,
  alias_version           text NOT NULL,
  total_inr               integer NOT NULL,
  requires_reconfirmation boolean NOT NULL,
  snapshot                jsonb NOT NULL,
  created_at              timestamptz NOT NULL DEFAULT now(),
  expires_at              timestamptz NOT NULL,
  consumed_at             timestamptz,
  outcome                 text CHECK (outcome IN ('ORDER_PLACED','RECONFIRMATION_ISSUED')),
  outcome_order_id        uuid,
  outcome_reconfirm_hash  bytea REFERENCES confirmations(id_hash),
  CHECK ((status = 'CONSUMED') = (outcome IS NOT NULL)),
  CHECK (outcome IS DISTINCT FROM 'ORDER_PLACED' OR outcome_order_id IS NOT NULL),
  CHECK (outcome IS DISTINCT FROM 'RECONFIRMATION_ISSUED' OR outcome_reconfirm_hash IS NOT NULL),
  CHECK ((kind = 'reconfirm') = (parent_hash IS NOT NULL AND key_id IS NOT NULL))
);
CREATE UNIQUE INDEX one_live_preview_per_user ON confirmations (user_id)
  WHERE status = 'ISSUED' AND kind = 'preview';
CREATE INDEX confirmations_user_idx ON confirmations (user_id, created_at DESC);

CREATE TABLE orders (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id               uuid NOT NULL REFERENCES users(id),
  restaurant_id         text NOT NULL REFERENCES restaurants(id),
  confirmation_hash     bytea NOT NULL UNIQUE REFERENCES confirmations(id_hash),
  snapshot_hash         bytea NOT NULL CHECK (octet_length(snapshot_hash) = 32),
  snapshot              jsonb NOT NULL,
  total_inr             integer NOT NULL CHECK (total_inr > 0),
  eta_minutes           integer NOT NULL CHECK (eta_minutes > 0),
  delivery_address_line text NOT NULL,
  delivery_lat          double precision NOT NULL,
  delivery_lng          double precision NOT NULL,
  delivery_point_source text NOT NULL,
  placed_at             timestamptz NOT NULL,
  accepted_at           timestamptz NOT NULL,
  preparing_at          timestamptz NOT NULL,
  out_for_delivery_at   timestamptz NOT NULL,
  delivered_at          timestamptz NOT NULL,
  cancelled_at          timestamptz,
  cancel_reason         text,
  CHECK (placed_at < accepted_at AND accepted_at < preparing_at
         AND preparing_at < out_for_delivery_at AND out_for_delivery_at < delivered_at),
  CHECK (cancelled_at IS NULL OR cancelled_at < preparing_at)
);
CREATE INDEX orders_user_idx ON orders (user_id, placed_at DESC);
ALTER TABLE confirmations
  ADD CONSTRAINT confirmations_outcome_order_fk FOREIGN KEY (outcome_order_id) REFERENCES orders(id);

CREATE TABLE order_items (
  order_id       uuid NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  dish_id        text NOT NULL REFERENCES dishes(id),
  name_snapshot  text NOT NULL,
  unit_price_inr integer NOT NULL CHECK (unit_price_inr > 0),
  quantity       smallint NOT NULL CHECK (quantity BETWEEN 1 AND 50),
  PRIMARY KEY (order_id, dish_id)
);

CREATE TABLE genie_sessions (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  version    bigint NOT NULL DEFAULT 0,
  state      text NOT NULL,
  pending    jsonb NOT NULL DEFAULT '{{}}',
  history    jsonb NOT NULL DEFAULT '[]',
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX genie_sessions_user_idx ON genie_sessions (user_id);

CREATE TABLE audit_log (
  id      bigserial PRIMARY KEY,
  at      timestamptz NOT NULL DEFAULT now(),
  user_id uuid,
  surface text NOT NULL CHECK (surface IN ('mcp','rest','genie','system','admin')),
  action  text NOT NULL,
  target  text,
  outcome text NOT NULL,
  detail  jsonb NOT NULL DEFAULT '{{}}'
);
CREATE INDEX audit_log_user_idx ON audit_log (user_id, at DESC);
"""

DOWNGRADE_SQL = """
DROP TABLE IF EXISTS audit_log, genie_sessions, order_items CASCADE;
ALTER TABLE IF EXISTS confirmations DROP CONSTRAINT IF EXISTS confirmations_outcome_order_fk;
DROP TABLE IF EXISTS orders, confirmations, cart_items, carts, dishes, restaurants,
  catalogue_state, auth_tokens, user_profiles, users CASCADE;
DROP FUNCTION IF EXISTS bump_catalogue_version();
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
