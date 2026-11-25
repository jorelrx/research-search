CREATE CONSTRAINT book_v_id IF NOT EXISTS
FOR (b:Book) REQUIRE (b.v, b.id) IS UNIQUE;

CREATE CONSTRAINT fragment_v_key IF NOT EXISTS
FOR (f:Fragment) REQUIRE (f.v, f.key) IS UNIQUE;

CREATE CONSTRAINT division_v_book_path IF NOT EXISTS
FOR (d:Division) REQUIRE (d.v, d.book_id, d.path) IS UNIQUE;

CREATE INDEX fragment_v_book IF NOT EXISTS
FOR (f:Fragment) ON (f.v, f.book_id);

CREATE CONSTRAINT concept_v_id IF NOT EXISTS
FOR (c:Concept) REQUIRE (c.v, c.id) IS UNIQUE;

CREATE CONSTRAINT claim_v_id IF NOT EXISTS
FOR (c:Claim) REQUIRE (c.v, c.id) IS UNIQUE;

CREATE CONSTRAINT author_v_key IF NOT EXISTS
FOR (a:Author) REQUIRE (a.v, a.key) IS UNIQUE;
