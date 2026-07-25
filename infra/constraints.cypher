CREATE CONSTRAINT livro_id IF NOT EXISTS FOR (n:Livro) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT autor_slug IF NOT EXISTS FOR (n:Autor) REQUIRE n.slug IS UNIQUE;
CREATE CONSTRAINT assunto_nome IF NOT EXISTS FOR (n:Assunto) REQUIRE n.nome IS UNIQUE;
CREATE CONSTRAINT divisao_chave IF NOT EXISTS FOR (n:Divisao) REQUIRE n.chave IS UNIQUE;
CREATE CONSTRAINT fragmento_chave IF NOT EXISTS FOR (n:Fragmento) REQUIRE n.chave IS UNIQUE;
CREATE CONSTRAINT nota_chave IF NOT EXISTS FOR (n:Nota) REQUIRE n.chave IS UNIQUE;
CREATE CONSTRAINT entidade_chave IF NOT EXISTS FOR (n:Entidade) REQUIRE n.chave IS UNIQUE;
CREATE INDEX entidade_nome IF NOT EXISTS FOR (n:Entidade) ON (n.nome_canonico);
CREATE INDEX fragmento_livro IF NOT EXISTS FOR (n:Fragmento) ON (n.livro_id);
