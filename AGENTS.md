# Privacidade no repositório

- Usa dados sintéticos e imagens geradas para testes, documentação e exemplos. Mantém amostras privadas fora do repositório e recebe o caminho através de argumentos ou variáveis de ambiente.
- Exclui dados pessoais e fotografias pessoais dos commits. Isto inclui rostos reconhecíveis, nomes e contactos privados, identificadores, caminhos de perfis locais, EXIF com localização ou números de série, relatórios com metadados e derivados como miniaturas e pré-visualizações.
- Confirma os ficheiros preparados para commit com `git diff --cached --name-status` e inspeciona os conteúdos e metadados dos novos binários. Para a autoria dos commits, usa um nome de projeto e um endereço sem dados pessoais.
- Se encontrares material pessoal no histórico, evita voltar a publicá-lo. Identifica os ficheiros e referências afetados sem reproduzir os dados no relatório.
