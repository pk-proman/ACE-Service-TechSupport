CREATE TABLE "Customer" (id serial PRIMARY KEY, name text, region text, "createdAt" timestamptz DEFAULT now(), "updatedAt" timestamptz NOT NULL DEFAULT now(), balance numeric DEFAULT 1.50);
INSERT INTO "Customer" (name, region) SELECT 'Customer ' || g, 'WEST' FROM generate_series(1,60) g;
CREATE TABLE "User" (id serial PRIMARY KEY, email text, "passwordHash" text);
INSERT INTO "User" (email, "passwordHash") VALUES ('a@x.in', 'secret-hash');
CREATE TABLE "PartnerApiKey" (id serial PRIMARY KEY, "keyHash" text);
CREATE TABLE "UserPushToken" (id serial PRIMARY KEY, token text);
CREATE TABLE "CustomerSite" (id text PRIMARY KEY, "customerId" int, "siteName" text, city text,
  "createdAt" timestamptz DEFAULT now(), "updatedAt" timestamptz NOT NULL);
INSERT INTO "CustomerSite" (id, "customerId", "siteName", city, "updatedAt") VALUES ('s-1', 1, 'Plant A', 'Pune', now());
CREATE TABLE "Ticket" (id text PRIMARY KEY, "ticketNo" text, status text, subject text, "closedAt" timestamptz,
  "createdAt" timestamptz DEFAULT now(), "updatedAt" timestamptz NOT NULL);
INSERT INTO "Ticket" (id, "ticketNo", status, subject, "updatedAt") VALUES ('t-1', 'T-1', 'OPEN', 'Noise', now());
CREATE TABLE "NoId" (code text, v int);
CREATE TABLE "AuditLog" (id serial PRIMARY KEY, note text);
