"""Testes da entrega final (T03) e do relatório anual (T04). Sem LLM, preços reais ou rede."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from decisao import precos as px
from decisao.avaliador import avaliar_e_gravar
from decisao.entrega import EntregaIncompleta, compor, entregar
from decisao.registro import Registro
from decisao.relatorio import ConfigRelatorio, csv_resumo, gerar, gerar_e_gravar, wilson
from decisao.validador import congelar
from tests.test_decisao import UNIVERSO, Base, analise, escrever_precos, evidencias

AGORA = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


# ----------------------------------------------------------------------------------------------------- T03
class EntregaTests(Base):
    def congelar(self, direcao: str | None = None) -> dict:
        a = analise()
        if direcao:
            a["direcao"] = direcao
        return congelar(a, evidencias(), self.registro, universo=UNIVERSO, calendario=self.precos.calendario,
                        candidatos=["CSAN3"])[1]

    def test_entrega_completa_separa_previsao_e_resultado(self):
        decisao = self.congelar("negativo")
        avaliacao = avaliar_e_gravar(decisao, self.precos, self.registro)
        final = compor(self.registro, decisao["decision_id"], agora=AGORA)
        self.assertEqual(final["status"], "complete")
        conhecido, observado = final["known_at_event"], final["observed_after_event"]["historical_evaluation"]
        self.assertEqual(conhecido["frozen_decision"]["decision_id"], decisao["decision_id"])
        self.assertEqual(conhecido["analysis"]["direcao"], "negativo")
        self.assertEqual(observado["evaluation_id"], avaliacao["evaluation_id"])
        # não recalcula: o resultado principal é cópia da avaliação
        self.assertEqual(observado["primary_results"], avaliacao["primary_results"])
        complementares = [r["horizon_days"] for r in observado["complementary_results"][0]["results"]]
        self.assertEqual(complementares, [1, 20, 60])
        self.assertIn("causou", final["limitations"]["nota"])

    def test_citacoes_preservam_descricao_e_trechos(self):
        decisao = self.congelar()
        final = compor(self.registro, decisao["decision_id"], agora=AGORA)
        citadas = final["known_at_event"]["event"]["evidencias"]
        self.assertEqual([c["id"] for c in citadas], decisao["evidencias"])
        por_id = {ev["id"]: ev for ev in evidencias()["evidencias"]}
        for c in citadas:
            self.assertEqual((c["descricao"], c["segmentos"]), (por_id[c["id"]]["descricao"], por_id[c["id"]]["segmentos"]))
        for afirmacao in final["known_at_event"]["analysis"]["afirmacoes"]:
            self.assertTrue(set(afirmacao["evidencias"]) <= set(por_id))

    def test_estados(self):
        indeterminada = self.congelar()
        avaliar_e_gravar(indeterminada, self.precos, self.registro)
        self.assertEqual(compor(self.registro, indeterminada["decision_id"])["status"], "not_evaluable")

        direcional = self.congelar("positivo")
        self.assertEqual(compor(self.registro, direcional["decision_id"])["status"], "provisional")
        escrever_precos(self.csv, fim="2025-03-10")
        avaliar_e_gravar(direcional, px.carregar(self.csv, tickers={"CSAN3"}), self.registro)
        self.assertEqual(compor(self.registro, direcional["decision_id"])["status"], "partial")

    def test_idempotente_e_append_only(self):
        decisao = self.congelar()
        avaliar_e_gravar(decisao, self.precos, self.registro)
        e1 = entregar(self.registro, decisao["decision_id"])
        e2 = entregar(self.registro, decisao["decision_id"])
        self.assertEqual((e1["record_id"], e1["delivered_at"]), (e2["record_id"], e2["delivered_at"]))
        self.assertEqual(len(self.registro.listar("entrega")), 1)

    def test_entrada_adulterada_ou_ausente(self):
        decisao = self.congelar()
        caminho = self.registro.caminho("analise", decisao["provenance"]["analysis_sha256"])
        adulterada = json.loads(caminho.read_text(encoding="utf-8"))
        adulterada["direcao"] = "positivo"
        caminho.write_text(json.dumps(adulterada), encoding="utf-8")
        with self.assertRaises(EntregaIncompleta):
            compor(self.registro, decisao["decision_id"])
        with self.assertRaises(EntregaIncompleta):
            compor(self.registro, "dec_inexistente")


# ----------------------------------------------------------------------------------------------------- T04
class Sintetico:
    """Grava validações, decisões e avaliações mínimas direto no registro, com cenários controlados."""

    def __init__(self, registro: Registro):
        self.registro, self.n = registro, 0

    def caso(self, *, ano=2025, direcao="positivo", retornos=None, status="valid", modelo="m1", prompt="p1",
             ticker="AAA3", classe="outro", confianca="media", versao_precos="pv1", protocolo=None,
             validated_at="2026-01-01T00:00:00Z", avaliar=True, data_corte=None, operaveis=None):
        self.n += 1
        protocolo = protocolo or f"PROT-{self.n}"
        data_corte = data_corte or f"{ano}-03-{(self.n % 27) + 1:02d}"
        report_id, decision_id = f"val_{self.n:04d}_{modelo}_{validated_at[:4]}", f"dec_{self.n:04d}_{modelo}"
        prov = {"modelo": modelo, "prompt_hash": prompt, "analysis_schema_version": "0.2", "analysis_sha256": "a",
                "evidence_sha256": "e", "taxonomia": "cvm44_art2/1.0", "report_id": report_id}
        self.registro.gravar("validacao", report_id, {
            "report_id": report_id, "decision_id": decision_id if status == "valid" else None, "status": status,
            "validated_at": validated_at, "data_corte": data_corte, "erros": [], "avisos": [],
            "documento_ref": {"protocolo": protocolo, "versao": 1, "sha256": "s"}, "provenance": prov})
        if status != "valid":
            return None
        self.registro.gravar("decisao", decision_id, {
            "schema_version": "1.0", "decision_id": decision_id, "status": "frozen", "data_corte": data_corte,
            "decision_key": {"protocolo": protocolo, "versao": 1, "data_corte": data_corte}, "decision_version": 1,
            "ativos": [ticker], "evento": {"classe": [classe], "taxonomia": "cvm44_art2/1.0", "grupo_severidade": "outro"},
            "decision": {"direcao": direcao, "severidade": "media", "confianca": confianca, "horizonte_primario_dias": 5,
                         "avaliavel_direcionalmente": direcao in ("positivo", "negativo")},
            "provenance": prov})
        if not avaliar:
            return decision_id
        retornos = retornos or {}
        resultados = []
        for h in (1, 5, 20, 60):
            r = retornos.get(h, 0.01)
            if r == "pending":
                resultados.append({"horizon_days": h, "status": "pending", "date": None})
            elif r == "insufficient":
                resultados.append({"horizon_days": h, "status": "insufficient_price_data", "date": "x"})
            else:
                from decisao.avaliador import resultado_direcional
                resultado = {"horizon_days": h, "status": "complete", "date": "x", "abnormal_return": r,
                             "direction_result": resultado_direcional(direcao, r)}
                if operaveis is not None and h in operaveis:
                    resultado["operable"] = {"status": "complete", "abnormal_return": operaveis[h],
                                             "direction_result": resultado_direcional(direcao, operaveis[h])}
                resultados.append(resultado)
        estados = {r["status"] for r in resultados}
        status_aval = ("insufficient_price_data" if "insufficient_price_data" in estados else
                       "complete" if estados == {"complete"} else "partial")
        evaluation_id = f"eval_{self.n:04d}_{versao_precos}"
        self.registro.gravar("avaliacao", evaluation_id, {
            "schema_version": "1.0", "evaluation_id": evaluation_id, "decision_id": decision_id, "status": status_aval,
            "evaluated_at": "2026-11-29T00:00:00Z",
            "price_policy": {"base_rule": "previous_trading_day_close", "price_type": "adjusted_close",
                             "benchmark": "^BVSP"},
            "assets": [{"ticker": ticker, "status": status_aval, "base": {}, "results": resultados}],
            "provenance": {"price_data_version": versao_precos}})
        return decision_id


class RelatorioTests(Base):
    def setUp(self):
        super().setUp()
        self.s = Sintetico(self.registro)

    def relatorio(self, **kw) -> dict:
        relatorios = gerar(self.registro, ConfigRelatorio(ano=2025, **kw), AGORA)
        self.assertEqual(len(relatorios), 1)
        return relatorios[0]

    def test_funil_cobertura_e_reconciliacao(self):
        self.s.caso(direcao="positivo", retornos={h: 0.02 for h in (1, 5, 20, 60)})        # 4 acertos
        self.s.caso(direcao="negativo", retornos={h: 0.02 for h in (1, 5, 20, 60)})        # 4 erros
        self.s.caso(direcao="indeterminado")                                                 # abstenção
        self.s.caso(direcao="positivo", retornos={60: "pending"})                           # horizonte não maduro
        self.s.caso(direcao="positivo", retornos={1: "insufficient"})                       # preço ausente
        self.s.caso(status="invalid")
        self.s.caso(status="not_actionable")
        r = self.relatorio(esperados=tuple(f"PROT-{i}" for i in range(1, 9)))
        f = r["funnel"]
        self.assertEqual((f["inference_outputs"], f["valid_analyses"], f["invalid_analyses"], f["not_actionable"]),
                         (7, 5, 1, 1))
        self.assertEqual((f["frozen_decisions"], f["directional_decisions"], f["abstentions"]), (5, 4, 1))
        self.assertEqual((f["observations"], f["mature_observations"], f["complete_price_observations"]), (20, 19, 18))
        self.assertEqual(f["scored_observations"], 14)
        self.assertEqual((f["missing_outputs"], r["data_quality"]["missing_protocols"]), (1, ["PROT-8"]))
        self.assertTrue(all(v for v in r["reconciliation"].values() if v is not None))
        self.assertEqual({k: v for k, v in r["coverage"].items() if k != "final_operable"},
                         {"freezing": round(5 / 7, 6), "directional": 0.8,
                          "prices": round(18 / 19, 6), "final": round(14 / 19, 6)})
        self.assertEqual(r["status"], "partial")

    def test_metricas_por_horizonte(self):
        for _ in range(8):
            self.s.caso(direcao="positivo", retornos={5: 0.03})
        for _ in range(2):
            self.s.caso(direcao="positivo", retornos={5: -0.01})
        self.s.caso(direcao="indeterminado", retornos={5: 0.5})
        h5 = next(h for h in self.relatorio()["horizons"] if h["horizon_days"] == 5)
        self.assertEqual((h5["sample_size"], h5["correct"], h5["incorrect"], h5["not_applicable"]), (10, 8, 2, 1))
        self.assertEqual(h5["hit_rate"], 0.8)
        self.assertAlmostEqual(h5["hit_rate_ci95"]["low"], 0.4902, places=4)
        self.assertAlmostEqual(h5["hit_rate_ci95"]["high"], 0.9433, places=4)
        self.assertEqual(h5["confusion_matrix"]["predicted_positivo_actual_positive"], 8)
        self.assertEqual(h5["confusion_matrix"]["predicted_positivo_actual_negative"], 2)
        self.assertEqual(h5["by_class"]["positivo"]["precision"], 0.8)
        self.assertEqual(h5["abnormal_return"]["n"], 11)            # inclui a abstenção
        self.assertEqual(h5["signed_abnormal_return"]["n"], 10)      # só as direcionais
        self.assertAlmostEqual(h5["signed_abnormal_return"]["mean"], (8 * 0.03 - 2 * 0.01) / 10, places=6)

    def test_medida_operavel_ao_lado_da_do_evento(self):
        # 3 decisões positivas acertam no evento; depois da abertura seguinte, só 1 continua acertando
        for operavel in (0.02, -0.01, -0.03):
            self.s.caso(direcao="positivo", retornos={5: 0.05}, operaveis={5: operavel})
        self.s.caso(direcao="positivo", retornos={5: 0.05})                  # avaliação antiga, sem medida operável
        h5 = next(h for h in self.relatorio()["horizons"] if h["horizon_days"] == 5)
        self.assertEqual((h5["sample_size"], h5["hit_rate"]), (4, 1.0))
        op = h5["operable"]
        self.assertEqual((op["sample_size"], op["correct"], op["incorrect"], op["unavailable"]), (3, 1, 2, 1))
        self.assertAlmostEqual(op["hit_rate"], 1 / 3, places=6)
        par = h5["event_vs_operable"]
        self.assertEqual((par["n"], par["event_hit_rate"], par["event_correct_operable_incorrect"]), (3, 1.0, 2))
        self.assertAlmostEqual(par["difference"], 2 / 3, places=6)

    def test_avaliacao_nova_substitui_a_antiga_dos_mesmos_precos(self):
        decision_id = self.s.caso(direcao="positivo", retornos={5: 0.05})            # avaliador 1.0, sem operável
        antiga = self.registro.listar("avaliacao")[0]
        nova = json.loads(json.dumps(antiga))
        nova.update({"evaluation_id": "eval_nova", "evaluated_at": "2026-11-30T00:00:00Z"})
        nova["price_policy"]["operable_entry_rule"] = "next_trading_day_open"
        nova["provenance"]["evaluator_version"] = "1.1"
        for r in nova["assets"][0]["results"]:
            r["operable"] = {"status": "complete", "abnormal_return": -0.01, "direction_result": "incorrect"}
        self.registro.gravar("avaliacao", "eval_nova", nova)
        [relatorio] = gerar(self.registro, ConfigRelatorio(ano=2025), AGORA)
        self.assertEqual({o["evaluation_id"] for o in relatorio["observations_index"]}, {"eval_nova"})
        self.assertEqual(relatorio["horizons"][1]["operable"]["sample_size"], 1)
        self.assertEqual(decision_id, relatorio["observations_index"][0]["decision_id"])

    def test_baselines_operaveis_calibrados_na_medida_operavel(self):
        self.s.caso(ano=2024, retornos={5: 0.02}, operaveis={5: -0.02})          # calibração: evento +, operável −
        self.s.caso(ano=2025, retornos={5: 0.02}, operaveis={5: -0.01})
        maiorias = {b["measure"]: b["calibration"]["majority"] for b in self.relatorio()["baselines"]
                    if b["baseline"] == "majority_direction" and b["horizon_days"] == 5}
        self.assertEqual(maiorias, {"event": "positivo", "operable": "negativo"})

    def test_wilson(self):
        self.assertEqual(wilson(0, 0), {"low": None, "high": None})
        ci = wilson(5, 5)
        self.assertEqual(ci["high"], 1.0)
        self.assertLess(ci["low"], 1.0)

    def test_versoes_nao_se_misturam(self):
        self.s.caso(modelo="m1")
        self.s.caso(modelo="m2")
        self.s.caso(modelo="m1", prompt="p2")
        self.s.caso(modelo="m1", versao_precos="pv2")
        relatorios = gerar(self.registro, ConfigRelatorio(ano=2025), AGORA)
        chaves = {(r["model_version"]["modelo"], r["model_version"]["prompt_hash"],
                   r["model_version"]["price_data_version"]) for r in relatorios}
        self.assertEqual(chaves, {("m1", "p1", "pv1"), ("m1", "p1", "pv2"), ("m2", "p1", "pv1"), ("m1", "p2", "pv1")})

    def test_periodo_pela_data_corte_e_saida_mais_recente_por_documento(self):
        self.s.caso(ano=2024)
        self.s.caso(protocolo="DOC", data_corte="2025-05-02", validated_at="2026-01-01T00:00:00Z", direcao="positivo")
        self.s.caso(protocolo="DOC", data_corte="2025-05-02", validated_at="2026-02-01T00:00:00Z", direcao="negativo")
        r = self.relatorio()
        self.assertEqual(r["funnel"]["inference_outputs"], 1)
        self.assertEqual({o["decision_id"] for o in r["observations_index"]}, {"dec_0003_m1"})

    def test_baselines_usam_so_a_calibracao(self):
        self.s.caso(ano=2024, direcao="positivo", retornos={h: -0.02 for h in (1, 5, 20, 60)})   # calibração: negativo
        self.s.caso(ano=2025, direcao="positivo", retornos={h: 0.02 for h in (1, 5, 20, 60)})
        r = self.relatorio()
        maioria = next(b for b in r["baselines"] if b["baseline"] == "majority_direction" and b["horizon_days"] == 5
                       and b["measure"] == "event")
        self.assertEqual(maioria["calibration"]["majority"], "negativo")
        self.assertEqual(maioria["on_all_complete"]["hit_rate"], 0.0)
        sempre = next(b for b in r["baselines"] if b["baseline"] == "always_positive" and b["horizon_days"] == 5
                      and b["measure"] == "event")
        self.assertEqual(sempre["on_all_complete"]["hit_rate"], 1.0)
        with self.assertRaises(ValueError):
            ConfigRelatorio(ano=2025, anos_calibracao=(2024, 2025))

    def test_baselines_sem_calibracao_ficam_indisponiveis(self):
        self.s.caso()
        estados = {b["baseline"]: b["status"] for b in self.relatorio()["baselines"]
                   if b["horizon_days"] == 5 and b["measure"] == "event"}
        self.assertEqual(estados, {"majority_direction": "unavailable", "always_positive": "ok",
                                   "stratified_random": "unavailable"})

    def test_sorteio_estratificado_e_reproduzivel(self):
        self.s.caso(ano=2024, retornos={5: 0.01})
        self.s.caso(ano=2024, retornos={5: -0.01})
        for _ in range(6):
            self.s.caso()
        sorteio = lambda: [b["on_all_complete"] for b in self.relatorio()["baselines"]
                           if b["baseline"] == "stratified_random" and b["measure"] == "event"]
        self.assertEqual(sorteio(), sorteio())

    def test_cortes_marcam_amostra_pequena(self):
        self.s.caso(ticker="AAA3")
        self.s.caso(ticker="BBB3")
        cortes = [c for c in self.relatorio(min_sample_size=20)["slices"] if c["slice"] == "ticker"]
        self.assertEqual({c["value"] for c in cortes}, {"AAA3", "BBB3"})
        self.assertTrue(all(c["sample_too_small"] for c in cortes))

    def test_idempotente_e_proveniencia(self):
        self.s.caso()
        r1 = gerar_e_gravar(self.registro, ConfigRelatorio(ano=2025))[0]
        r2 = gerar_e_gravar(self.registro, ConfigRelatorio(ano=2025))[0]
        self.assertEqual((r1["report_id"], r1["generated_at"]), (r2["report_id"], r2["generated_at"]))
        self.assertTrue(self.registro.caminho("relatorio", r1["report_id"]).with_suffix(".csv").is_file())
        self.s.caso()
        self.assertNotEqual(gerar(self.registro, ConfigRelatorio(ano=2025), AGORA)[0]["report_id"], r1["report_id"])
        self.assertFalse(r1["runtime"]["gpu_used"] or r1["runtime"]["network_used"])

    def test_csv_resumo(self):
        self.s.caso()
        linhas = csv_resumo(self.relatorio()).strip().splitlines()
        self.assertEqual(len(linhas), 5)
        self.assertTrue(linhas[0].startswith("report_id,modelo,horizon_days"))

    def test_desempenho_cenario_inicial(self):
        for i in range(1863):
            self.s.caso(direcao=("positivo", "negativo", "indeterminado")[i % 3], ticker=f"T{i % 50:03d}3",
                        retornos={h: ((i * 7919 + h) % 200 - 100) / 1000 for h in (1, 5, 20, 60)})
        relatorio = self.relatorio()
        self.assertEqual(relatorio["funnel"]["frozen_decisions"], 1863)
        self.assertLess(relatorio["runtime"]["duration_ms"], 300_000)


if __name__ == "__main__":
    unittest.main()
