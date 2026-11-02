import json
from pathlib import Path
from .base import FlightProvider,ProcessProvider

def registry():
    entries=json.loads((Path(__file__).resolve().parents[1]/'sources.yaml').read_text())['providers']
    return {e['provider_id']:(ProcessProvider(e) if e['provider_id'] in ('google_flights','tongcheng','agoda') else FlightProvider(e)) for e in entries}

def catalog_view(snapshot):
    """Read-only catalog facts stay separate from this comparison's observations."""
    current={entry['provider_id']:entry for entry in snapshot.get('coverage',{}).get('sources',[])}
    missing=snapshot.get('status')=='missing'
    return [dict(provider_id=pid,capabilities=provider.capabilities(),current_query=current.get(pid,{
        'provider_id':pid,'status':'not_requested','reason':'no_comparison' if missing else 'outside_query_scope'}))
        for pid,provider in registry().items()]
