"""
DualArbAgent — Busca mercados onde mid(YES) + mid(NO) < threshold e compra as duas pontas.

Lógica:
  - Em cada ciclo, varre as páginas de mercados ativos.
  - Para cada mercado binário (YES + NO), busca os midpoints de ambos os tokens.
  - Se YES_mid + NO_mid < threshold, há garantia de lucro na resolução:
      custo total < $1,00 garantido na liquidação.
  - Coloca ordens BUY limit em ambas as pontas ao preço mid encontrado.
  - Controla quantos arbs simultâneos o agente pode ter abertos.

Parâmetros de config (config/agents/dual_arb_agent.yaml):
  threshold          : float  — soma máxima para considerar oportunidade (default 0.98)
  order_size_usdc    : float  — USDC por ponta (total = 2x esse valor por arb)
  max_active_arbs    : int    — máximo de mercados em arb simultâneos
  scan_page_limit    : int    — páginas de mercados varridas por ciclo
  min_liquidity_usdc : float  — ignora mercados sem bid/ask visíveis (midpoint == 0)
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Optional

from core.agent_base import AgentBase
from core.market_client import MarketClient
from utils.helpers import round_price


@dataclass
class _ArbPosition:
    """Registra um arb aberto."""
    condition_id: str
    yes_token_id: str
    no_token_id: str
    yes_price: float
    no_price: float
    edge: float                          # 1.0 - (yes + no)
    yes_order_id: Optional[str] = None
    no_order_id: Optional[str] = None


class DualArbAgent(AgentBase):
    """
    Compra YES e NO de mercados onde a soma dos midpoints está abaixo do threshold.

    O lucro é garantido na resolução: qualquer que seja o resultado (YES ou NO),
    um dos tokens liquida em $1,00, recuperando mais do que o custo total pago.
    """

    def __init__(self, name: str, config: dict, client: MarketClient):
        super().__init__(name, config, client)

        self.threshold: float = config.get("threshold", 0.98)
        self.order_size_usdc: float = config.get("order_size_usdc", 50.0)
        self.max_active_arbs: int = config.get("max_active_arbs", 5)
        self.scan_page_limit: int = config.get("scan_page_limit", 10)
        self.min_liquidity_usdc: float = config.get("min_liquidity_usdc", 1.0)

        # condition_id -> _ArbPosition
        self._active_arbs: dict[str, _ArbPosition] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def on_start(self) -> None:
        self.log_info(
            "DualArbAgent started | threshold=%.3f order_size=%.2f USDC max_arbs=%d",
            self.threshold, self.order_size_usdc, self.max_active_arbs,
        )
        balance = await self.client.get_balance()
        self.log_info("USDC balance disponível: %.2f", balance)

    async def on_stop(self) -> None:
        self.log_info(
            "DualArbAgent encerrado | arbs abertos: %d", len(self._active_arbs)
        )

    # ------------------------------------------------------------------
    # Ciclo principal
    # ------------------------------------------------------------------

    async def run_cycle(self) -> None:
        """
        1. Remove arbs já encerrados (orders preenchidas ou canceladas).
        2. Varre mercados em busca de novas oportunidades.
        3. Entra nos melhores arbs disponíveis até max_active_arbs.
        """
        if len(self._active_arbs) >= self.max_active_arbs:
            self.log_info(
                "Limite de arbs atingido (%d/%d). Aguardando resolução.",
                len(self._active_arbs), self.max_active_arbs,
            )
            return

        slots_available = self.max_active_arbs - len(self._active_arbs)
        opportunities = await self._scan_markets()

        if not opportunities:
            self.log_info("Nenhuma oportunidade de arb encontrada neste ciclo.")
            return

        # Ordena pela maior margem (mais seguros primeiro)
        opportunities.sort(key=lambda x: x.edge, reverse=True)

        entered = 0
        for opp in opportunities:
            if entered >= slots_available:
                break
            if opp.condition_id in self._active_arbs:
                continue

            self.log_info(
                "Oportunidade | cond=%s YES=%.3f NO=%.3f soma=%.3f edge=%.3f",
                opp.condition_id[:12],
                opp.yes_price, opp.no_price,
                opp.yes_price + opp.no_price,
                opp.edge,
            )

            success = await self._enter_arb(opp)
            if success:
                self._active_arbs[opp.condition_id] = opp
                entered += 1

        if entered:
            self.log_info("Entrou em %d novo(s) arb(s). Total abertos: %d", entered, len(self._active_arbs))

    # ------------------------------------------------------------------
    # Varredura de mercados
    # ------------------------------------------------------------------

    async def _scan_markets(self) -> list[_ArbPosition]:
        """Pagina pelos mercados ativos e retorna oportunidades de arb."""
        opportunities: list[_ArbPosition] = []
        next_cursor = ""

        for page in range(self.scan_page_limit):
            try:
                resp = await self.client.get_markets(next_cursor)
            except Exception as exc:
                self.log_error("Erro ao buscar mercados (página %d): %s", page, exc)
                break

            markets = resp.get("data", [])
            next_cursor = resp.get("next_cursor", "")

            # Processa cada mercado em paralelo para economizar tempo
            results = await asyncio.gather(
                *[self._check_market(m) for m in markets],
                return_exceptions=True,
            )

            for result in results:
                if isinstance(result, _ArbPosition):
                    opportunities.append(result)
                elif isinstance(result, Exception):
                    self.log_warning("Erro ao checar mercado: %s", result)

            if not next_cursor or next_cursor == "LTE=":
                break  # Sem mais páginas

        return opportunities

    async def _check_market(self, market: dict) -> Optional[_ArbPosition]:
        """
        Verifica se um mercado tem oportunidade de arb.
        Retorna _ArbPosition se sim, None caso contrário.
        """
        tokens: list[dict] = market.get("tokens", [])
        condition_id: str = market.get("condition_id", "")

        # Apenas mercados binários (YES/NO) e não ativos no momento
        if len(tokens) != 2:
            return None
        if not market.get("active", False):
            return None
        if condition_id in self._active_arbs:
            return None

        # Identifica qual token é YES e qual é NO
        yes_token = next((t for t in tokens if t.get("outcome", "").upper() == "YES"), None)
        no_token = next((t for t in tokens if t.get("outcome", "").upper() == "NO"), None)

        if not yes_token or not no_token:
            return None

        yes_token_id: str = yes_token["token_id"]
        no_token_id: str = no_token["token_id"]

        # Busca midpoints em paralelo
        try:
            yes_mid, no_mid = await asyncio.gather(
                self.client.get_midpoint(yes_token_id),
                self.client.get_midpoint(no_token_id),
            )
        except Exception as exc:
            self.log_warning("Erro ao buscar midpoints cond=%s: %s", condition_id[:12], exc)
            return None

        # Ignora mercados sem liquidez (midpoint retorna 0)
        if yes_mid < self.min_liquidity_usdc / 100 or no_mid < self.min_liquidity_usdc / 100:
            return None

        yes_price = round_price(yes_mid)
        no_price = round_price(no_mid)
        soma = yes_price + no_price

        if soma >= self.threshold:
            return None

        return _ArbPosition(
            condition_id=condition_id,
            yes_token_id=yes_token_id,
            no_token_id=no_token_id,
            yes_price=yes_price,
            no_price=no_price,
            edge=round(1.0 - soma, 4),
        )

    # ------------------------------------------------------------------
    # Execução do arb
    # ------------------------------------------------------------------

    async def _enter_arb(self, arb: _ArbPosition) -> bool:
        """
        Coloca ordens BUY limit nas duas pontas simultaneamente.
        Retorna True se ambas foram enviadas com sucesso.
        """
        yes_task = self.safe_place_limit_order(
            token_id=arb.yes_token_id,
            side="BUY",
            price=arb.yes_price,
            size=self.order_size_usdc,
        )
        no_task = self.safe_place_limit_order(
            token_id=arb.no_token_id,
            side="BUY",
            price=arb.no_price,
            size=self.order_size_usdc,
        )

        results = await asyncio.gather(yes_task, no_task, return_exceptions=True)
        yes_result, no_result = results

        yes_ok = not isinstance(yes_result, Exception) and yes_result is not None
        no_ok = not isinstance(no_result, Exception) and no_result is not None

        if yes_ok and yes_result:
            arb.yes_order_id = yes_result.get("orderID")
        if no_ok and no_result:
            arb.no_order_id = no_result.get("orderID")

        if isinstance(yes_result, Exception):
            self.log_error("Falha ao colocar ordem YES: %s", yes_result)
        if isinstance(no_result, Exception):
            self.log_error("Falha ao colocar ordem NO: %s", no_result)

        if yes_ok and no_ok:
            self.log_info(
                "Arb entrado | cond=%s YES@%.3f NO@%.3f custo=%.2f edge=%.1f%%",
                arb.condition_id[:12],
                arb.yes_price, arb.no_price,
                (arb.yes_price + arb.no_price) * self.order_size_usdc,
                arb.edge * 100,
            )
            return True

        # Se apenas uma ponta foi preenchida, cancela para evitar posição descoberta
        if yes_ok and not no_ok and arb.yes_order_id:
            self.log_warning("Cancelando YES orphan order %s", arb.yes_order_id)
            await self._safe_cancel(arb.yes_order_id)
        if no_ok and not yes_ok and arb.no_order_id:
            self.log_warning("Cancelando NO orphan order %s", arb.no_order_id)
            await self._safe_cancel(arb.no_order_id)

        return False

    async def _safe_cancel(self, order_id: str) -> None:
        """Cancela uma order sem propagar exceção."""
        try:
            await self.client.cancel_order(order_id)
        except Exception as exc:
            self.log_error("Erro ao cancelar order %s: %s", order_id, exc)
