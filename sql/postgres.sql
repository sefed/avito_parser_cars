CREATE SCHEMA IF NOT EXISTS avito;

CREATE TABLE IF NOT EXISTS avito.listings (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    price_rub BIGINT,
    year INTEGER,
    mileage_km BIGINT,
    location TEXT,
    description TEXT,
    characteristics JSONB,
    photo_urls JSONB,
    parameters JSONB,
    equipment JSONB,
    seller JSONB,
    published_at TEXT,
    views BIGINT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    specification_url TEXT,
    detail_fetched_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS avito.car_parameters (
    listing_id TEXT NOT NULL REFERENCES avito.listings(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (listing_id, name)
);
CREATE TABLE IF NOT EXISTS avito.car_characteristics (
    listing_id TEXT NOT NULL REFERENCES avito.listings(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (listing_id, name)
);
CREATE TABLE IF NOT EXISTS avito.car_options (
    listing_id TEXT NOT NULL REFERENCES avito.listings(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    option TEXT NOT NULL,
    PRIMARY KEY (listing_id, section, option)
);
CREATE TABLE IF NOT EXISTS avito.car_photos (
    listing_id TEXT NOT NULL REFERENCES avito.listings(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position > 0),
    url TEXT NOT NULL,
    PRIMARY KEY (listing_id, position)
);
CREATE TABLE IF NOT EXISTS avito.car_sellers (
    listing_id TEXT PRIMARY KEY REFERENCES avito.listings(id) ON DELETE CASCADE,
    name TEXT,
    type TEXT,
    rating TEXT,
    reviews TEXT,
    url TEXT,
    contact_person TEXT
);
