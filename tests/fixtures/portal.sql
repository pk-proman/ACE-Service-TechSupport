CREATE TABLE "Customer" (id serial PRIMARY KEY, name text, region text, "createdAt" timestamptz DEFAULT now(), balance numeric DEFAULT 1.50);
INSERT INTO "Customer" (name, region) SELECT 'Customer ' || g, 'WEST' FROM generate_series(1,60) g;
CREATE TABLE "User" (id serial PRIMARY KEY, email text, "passwordHash" text);
INSERT INTO "User" (email, "passwordHash") VALUES ('a@x.in', 'secret-hash');
CREATE TABLE "PartnerApiKey" (id serial PRIMARY KEY, "keyHash" text);
CREATE TABLE "UserPushToken" (id serial PRIMARY KEY, token text);
