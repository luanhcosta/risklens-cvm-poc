#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
RAW_DIR="$PROJECT_DIR/data/raw"

download() {
  local url="$1"
  local destination="$2"
  local partial="${destination}.part"

  mkdir -p "$(dirname -- "$destination")"

  if [[ -s "$destination" ]]; then
    printf 'OK (existente)  %s\n' "${destination#"$PROJECT_DIR/"}"
    return
  fi

  printf 'Baixando       %s\n' "${destination#"$PROJECT_DIR/"}"
  curl \
    --fail \
    --location \
    --retry 5 \
    --retry-all-errors \
    --connect-timeout 30 \
    --continue-at - \
    --output "$partial" \
    "$url"
  mv -- "$partial" "$destination"
}

verify_zip() {
  local archive="$1"
  unzip -tq "$archive" >/dev/null
}

download_bcb_csv() {
  local url="$1"
  local destination="$2"
  local header

  download "$url" "$destination"
  header="$(head -n 1 "$destination" | tr -d '\r')"
  if [[ "$header" != '"data";"valor"' ]]; then
    printf 'ERRO: a API do BCB não devolveu CSV válido em %s\n' "$destination" >&2
    return 1
  fi
}

download_cvm_yearly() {
  local dataset="$1"
  local meta_url="$2"
  local data_base_url="$3"
  local filename_prefix="$4"
  local meta_filename="${meta_url##*/}"
  local year

  download "$meta_url" "$RAW_DIR/cvm/$dataset/meta/$meta_filename"
  for year in {2021..2026}; do
    download \
      "$data_base_url/${filename_prefix}_${year}.zip" \
      "$RAW_DIR/cvm/$dataset/${filename_prefix}_${year}.zip"
  done
}

download_cvm_yearly \
  "ipe" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/META/meta_ipe_cia_aberta.txt" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS" \
  "ipe_cia_aberta"

download_cvm_yearly \
  "dfp" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/META/meta_dfp_cia_aberta_txt.zip" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS" \
  "dfp_cia_aberta"

download_cvm_yearly \
  "itr" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/META/meta_itr_cia_aberta_txt.zip" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS" \
  "itr_cia_aberta"

download_cvm_yearly \
  "fca" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/META/fca_cia_aberta.zip" \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS" \
  "fca_cia_aberta"

download \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/META/meta_cad_cia_aberta.txt" \
  "$RAW_DIR/cvm/cad_cia_aberta/meta/meta_cad_cia_aberta.txt"
download \
  "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv" \
  "$RAW_DIR/cvm/cad_cia_aberta/cad_cia_aberta.csv"

download \
  "https://dados.cvm.gov.br/dados/FI/CAD/META/meta_registro_fundo_classe.zip" \
  "$RAW_DIR/cvm/cad_fundos/meta/meta_registro_fundo_classe.zip"
download \
  "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/registro_fundo_classe.zip" \
  "$RAW_DIR/cvm/cad_fundos/registro_fundo_classe.zip"
download \
  "https://dados.cvm.gov.br/dados/FI/CAD/META/meta_cad_fi.txt" \
  "$RAW_DIR/cvm/cad_fundos/meta/meta_cad_fi.txt"
download \
  "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi.csv" \
  "$RAW_DIR/cvm/cad_fundos/cad_fi.csv"
download \
  "https://dados.cvm.gov.br/dados/FI/CAD/META/meta_cad_fi.zip" \
  "$RAW_DIR/cvm/cad_fundos/meta/meta_cad_fi.zip"
download \
  "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi_hist.zip" \
  "$RAW_DIR/cvm/cad_fundos/cad_fi_hist.zip"

download \
  "https://dados.cvm.gov.br/dados/FI/DOC/CDA/META/meta_cda_fi_txt.zip" \
  "$RAW_DIR/cvm/cda/meta/meta_cda_fi_txt.zip"
for month in \
  202511 202512 \
  202601 202602 202603 202604 202605 202606 \
  202607 202608 202609 202610; do
  download \
    "https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/cda_fi_${month}.zip" \
    "$RAW_DIR/cvm/cda/cda_fi_${month}.zip"
done

download \
  "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/META/meta_inf_diario_fi.txt" \
  "$RAW_DIR/cvm/inf_diario/meta/meta_inf_diario_fi.txt"
for month in \
  202511 202512 \
  202601 202602 202603 202604 202605 202606 \
  202607 202608 202609 202610 202611; do
  download \
    "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_${month}.zip" \
    "$RAW_DIR/cvm/inf_diario/inf_diario_fi_${month}.zip"
done

BCB_BASE="https://api.bcb.gov.br/dados/serie/bcdata.sgs"
BCB_RANGE="formato=csv&dataInicial=01/01/2021&dataFinal=26/11/2026"
download_bcb_csv "$BCB_BASE.1/dados?$BCB_RANGE" "$RAW_DIR/bcb/sgs/1_usd_brl_venda.csv"
download_bcb_csv "$BCB_BASE.12/dados?$BCB_RANGE" "$RAW_DIR/bcb/sgs/12_cdi_diario.csv"
download_bcb_csv "$BCB_BASE.433/dados?$BCB_RANGE" "$RAW_DIR/bcb/sgs/433_ipca_mensal.csv"
download_bcb_csv "$BCB_BASE.1178/dados?$BCB_RANGE" "$RAW_DIR/bcb/sgs/1178_selic_anualizada_252.csv"

# A série 432 é diária inclusive em fins de semana. A API rejeita a janela
# completa, então a coleta é dividida por ano para permanecer dentro do limite.
for year in {2021..2025}; do
  download_bcb_csv \
    "$BCB_BASE.432/dados?formato=csv&dataInicial=01/01/${year}&dataFinal=31/12/${year}" \
    "$RAW_DIR/bcb/sgs/432_selic_meta_${year}.csv"
done
download_bcb_csv \
  "$BCB_BASE.432/dados?formato=csv&dataInicial=01/01/2026&dataFinal=26/11/2026" \
  "$RAW_DIR/bcb/sgs/432_selic_meta_2026.csv"

printf '\nValidando arquivos ZIP...\n'
while IFS= read -r -d '' archive; do
  verify_zip "$archive"
done < <(find "$RAW_DIR/cvm" -type f -name '*.zip' -print0)

printf 'Gerando checksums SHA-256...\n'
(
  cd "$PROJECT_DIR"
  find data/raw -type f ! -name '*.part' -print0 \
    | sort -z \
    | xargs -0 sha256sum > data/SHA256SUMS
)

printf '\nConcluído. Inventário: %s\n' "$PROJECT_DIR/data/SHA256SUMS"
