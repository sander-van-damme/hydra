"""Measure whether a Mesh peer that missed a room reset can rejoin safely."""
import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import ClientSession, ClientTimeout

from lab import Lab, wait


async def run(mesh, work):
    options = SimpleNamespace(mesh=mesh, work=work, nodes=3, veth=True, tls=False,
                              weights=None, speech=None, lock_manifest=None)
    metrics = {}
    lab = Lab(options, metrics)
    async with ClientSession(timeout=ClientTimeout(total=15)) as client:
        try:
            await lab.start(client)
            seed, current, stale = lab.nodes
            metrics["distinct_native_peers"] = len(lab.nodes)
            await stale.stop()
            await lab.wait_peers([seed, current])
            await lab.post(seed, "state", {"generation": 1, "reset": True})

            async def advanced():
                return (await current.status())["generation"] == 2

            await wait(advanced)
            await stale.start(await wait(current.discovery))
            await lab.wait_peers(lab.nodes)
            metrics["current_generation"] = (await current.status())["generation"]
            metrics["returning_generation"] = (await stale.status())["generation"]
            old_state = (await current.status())["rejected"]
            async with client.post(stale.base + "/api/state", json={"generation": 1, "note": "synthetic stale write"},
                                   headers={"Authorization": "Bearer " + lab.token}) as response:
                metrics["returning_peer_stale_write_http"] = response.status
                if response.status != 409:
                    response.raise_for_status()

            async def fenced():
                return (await current.status())["rejected"] > old_state

            if metrics["returning_peer_stale_write_http"] == 200:
                metrics["remote_stale_packet_rejected"] = await wait(fenced)
            metrics["current_notes"] = (await current.status())["notes"]
            metrics["returning_peer_accepted_a_local_stale_note"] = (await stale.status())["notes"] == 1
            state = await stale.status()
            await lab.post(stale, "state", {"generation": state["generation"], "sync": True})
            async def reconciled():
                return (await stale.status())["generation"] == 2

            try:
                metrics["automatic_generation_reconciliation"] = await wait(reconciled, 3)
            except TimeoutError:
                metrics["automatic_generation_reconciliation"] = False
            if metrics["current_notes"] != 0:
                metrics["status"] = "FAIL"
            elif metrics["automatic_generation_reconciliation"] and response.status == 409:
                metrics["status"] = "PASS"
            else:
                metrics["status"] = "PARTIAL"
            return metrics
        finally:
            await asyncio.gather(*(node.stop() for node in lab.nodes))


if __name__ == "__main__":
    from common import emit

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700)
    emit(asyncio.run(run(args.mesh.resolve(), args.work.resolve())))
