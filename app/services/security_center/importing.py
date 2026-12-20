from __future__ import annotations

import base64
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .common import SecurityError, digest, json_bytes, normalized_name, normalized_url, require_regular
from .parsers import parse_upload
from .store import SecurityStore

NS = uuid.UUID("2fd1d821-bd5e-4a92-8208-6a3be87667dc")
MAX_ROWS = 10000
MAX_CACHE = 64 * 1024 * 1024


def stable_id(kind, value):
    return str(uuid.uuid5(NS, kind + ":" + digest(value)))


def safe_existing_url(value):
    try:
        return normalized_url(value)
    except SecurityError:
        # An existing manual value is never rewritten merely to make it match an import.
        return None


class ImportManager:
    """Stage every source first, then commit one immutable, account-bound plan."""

    def __init__(self, store: SecurityStore, app_db: Path):
        self.store = store
        self.app_db = Path(app_db)
        if self.app_db.parent.resolve() != store.data_dir or self.app_db.name != "app.db":
            raise SecurityError("unsupported_database_path", "This package requires the existing /data/app.db configuration contract", 503)
        self._schema_lock = threading.Lock()
        self._schema_ready = False

    @contextmanager
    def connection(self):
        require_regular(self.app_db)
        c = sqlite3.connect(self.app_db.resolve().as_uri() + "?mode=rw", uri=True, timeout=20, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=15000")
        try:
            yield c
        finally:
            c.close()

    def _create_profile_schema(self, c):
        c.execute("""CREATE TABLE IF NOT EXISTS security_import_profiles(
            profile_id TEXT PRIMARY KEY,source_namespace TEXT NOT NULL,source_app TEXT NOT NULL,
            source_version TEXT NOT NULL,schema_version INTEGER NOT NULL,settings_json TEXT NOT NULL,
            metadata_json TEXT NOT NULL,summary_json TEXT NOT NULL,source_sha256 TEXT NOT NULL,
            created_at INTEGER NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS security_import_assets(
            asset_id TEXT PRIMARY KEY,profile_id TEXT NOT NULL REFERENCES security_import_profiles(profile_id) ON DELETE CASCADE,
            asset_path TEXT NOT NULL,mime_type TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,
            content BLOB NOT NULL,created_at INTEGER NOT NULL,UNIQUE(profile_id,asset_path))""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_security_import_assets_profile ON security_import_assets(profile_id)")

    def _ensure_schema(self):
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            # Reuse the modules that own the navigation and icon schemas.
            from app.storage.navigation_db import NavigationStore
            from app.storage.navigation_icon_db import NavigationIconStore
            NavigationStore(self.app_db)
            NavigationIconStore(self.app_db)
            with self.connection() as c:
                expected = {
                    "navigation_groups": {"group_id","name","sort_order","visibility","created_at","updated_at"},
                    "navigation_cards": {"card_id","node_id","container_id","card_type","title","group_id","icon_ref","internal_url","external_url","url_source","manual_lock","hidden","sort_order","desktop_layout_json","mobile_layout_json","settings_json","created_at","updated_at"},
                    "navigation_icon_cache": {"cache_id","icon_ref","mime_type","content","metadata_json","sha256","size_bytes","source","created_at","accessed_at"},
                }
                for table, columns in expected.items():
                    actual = {r["name"] for r in c.execute("PRAGMA table_info(" + table + ")")}
                    if not columns <= actual:
                        raise SecurityError("navigation_schema_mismatch", "Install the accepted T05 navigation and icon modules before importing", 503)
                c.execute("BEGIN IMMEDIATE")
                try:
                    existing = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='security_import_schema'").fetchone()
                    if existing:
                        row = c.execute("SELECT version FROM security_import_schema WHERE singleton=1").fetchone()
                        if not row or row[0] not in {1, 2}:
                            raise SecurityError("import_schema_newer", "The import schema requires a compatible package version", 503)
                        if row[0] == 1:
                            from .backup import create_app_snapshot
                            create_app_snapshot(self.store.data_dir, self.app_db)
                            self._create_profile_schema(c)
                            c.execute("UPDATE security_import_schema SET version=2 WHERE singleton=1")
                        else:
                            self._create_profile_schema(c)
                    else:
                        from .backup import create_app_snapshot
                        create_app_snapshot(self.store.data_dir, self.app_db)
                        c.execute("CREATE TABLE security_import_schema(singleton INTEGER PRIMARY KEY CHECK(singleton=1),version INTEGER NOT NULL)")
                        c.execute("INSERT INTO security_import_schema VALUES(1,2)")
                        c.execute("""CREATE TABLE security_import_sources(
                            source_key TEXT PRIMARY KEY,source_namespace TEXT NOT NULL,source_id TEXT NOT NULL,
                            card_id TEXT NOT NULL REFERENCES navigation_cards(card_id) ON DELETE CASCADE,
                            fingerprints_json TEXT NOT NULL,metadata_json TEXT NOT NULL,updated_at INTEGER NOT NULL)""")
                        c.execute("""CREATE TABLE security_import_commits(
                            preview_id TEXT PRIMARY KEY,preview_digest TEXT NOT NULL,commit_id TEXT NOT NULL UNIQUE,
                            actor TEXT NOT NULL,created_at INTEGER NOT NULL,receipt_json TEXT NOT NULL)""")
                        self._create_profile_schema(c)
                    self._migrate_docker_panel_namespace(c)
                    c.commit()
                except Exception:
                    c.rollback()
                    raise
            self._schema_ready = True

    @staticmethod
    def _migrate_docker_panel_namespace(c):
        """Docker-Panel imports used a per-version namespace (docker-panel:v2.3.1:schema4).
        Re-key them to the shared schema-4 namespace so importing a newer Docker-Panel
        backup updates the same cards instead of adding duplicates."""
        from .docker_panel import NAMESPACE
        rows = c.execute("SELECT source_key,source_id FROM security_import_sources WHERE source_namespace LIKE 'docker-panel:%:schema4'").fetchall()
        for row in rows:
            new_key = digest([NAMESPACE, row["source_id"]])
            if c.execute("SELECT 1 FROM security_import_sources WHERE source_key=?", (new_key,)).fetchone():
                c.execute("DELETE FROM security_import_sources WHERE source_key=?", (row["source_key"],))
            else:
                c.execute("UPDATE security_import_sources SET source_key=?,source_namespace=? WHERE source_key=?", (new_key, NAMESPACE, row["source_key"]))

    def stage(self, batch_id, actor, filename, raw):
        self.store.batch(batch_id,actor)
        parsed = parse_upload(filename,raw)
        return self.store.add_file(batch_id,actor,filename,raw,parsed)

    def _state(self, c):
        groups = [dict(r) for r in c.execute("SELECT * FROM navigation_groups ORDER BY group_id LIMIT ?", (MAX_ROWS+1,))]
        cards = [dict(r) for r in c.execute("SELECT * FROM navigation_cards ORDER BY card_id LIMIT ?", (MAX_ROWS+1,))]
        if len(groups)>MAX_ROWS or len(cards)>MAX_ROWS:
            raise SecurityError("navigation_too_large", "The navigation inventory exceeds this import batch limit", 413)
        icons = [dict(r) for r in c.execute("SELECT cache_id,icon_ref,mime_type,sha256,size_bytes FROM navigation_icon_cache ORDER BY cache_id")]
        links = [dict(r) for r in c.execute("SELECT * FROM security_import_sources ORDER BY source_key")]
        return {"groups":groups,"cards":cards,"icons":icons,"links":links}

    def _builtin_ids(self):
        path=Path(__file__).resolve().parents[2]/"assets"/"navigation-icons"/"catalog.json"
        try:
            data=json.loads(path.read_text(encoding="utf-8"))
            return {"builtin:"+str(item["id"]) for item in data["icons"]}
        except (OSError,ValueError,KeyError,TypeError):
            return set()

    def preview(self,batch_id,actor,decisions=None):
        self._ensure_schema()
        decisions=decisions or {}
        if not isinstance(decisions,dict) or len(decisions)>20000 or any(not isinstance(k,str) or not isinstance(v,str) for k,v in decisions.items()):
            raise SecurityError("invalid_decisions", "Conflict decisions must be a bounded string mapping",422)
        batch=self.store.files(batch_id,actor,documents=True)
        if batch["state"]!="staged" or not batch["files"]:
            raise SecurityError("batch_not_ready", "A staged batch needs at least one source file",409)
        with self.connection() as c:
            c.execute("BEGIN")
            state=self._state(c)
            c.commit()
        plan=self._plan(batch,state,decisions)
        public={k:v for k,v in plan.items() if k not in {"operations","source_links","new_groups","new_icons","source_profiles"}}
        return {**public,**self.store.save_preview(batch,actor,digest(state),plan)}

    def _plan(self,batch,state,decisions):
        conflicts=[]
        used=set()
        warnings=[]
        def choice(key,kind,label,options,protected=False):
            selected=decisions.get(key)
            used.add(key)
            if selected is not None and selected not in {item["id"] for item in options}:
                raise SecurityError("invalid_conflict_choice", "A conflict choice does not belong to this preview",422)
            conflicts.append({"id":key,"kind":kind,"label":label,"options":options,"selected":selected,"protected":protected})
            return selected

        documents=[]
        ignored=[]
        for source in batch["files"]:
            warnings.extend(source["issues"])
            if not source["supported"]:
                key="file:"+source["sha256"]
                selected=choice(key,"unsupported_file",source["name"],[{"id":"skip","label":"Skip this unsupported file explicitly"}])
                if selected=="skip":
                    ignored.append(source["sha256"])
                continue
            for doc in source["parsed"]["documents"]:
                documents.append((source["sha256"],doc))
        source_profiles = []
        source_profile_summaries = []
        for sha, doc in documents:
            profile = doc.get("source_profile")
            if not isinstance(profile, dict):
                continue
            profile_id = stable_id("source-profile", [doc["source_namespace"], sha])
            assets = []
            total_asset_bytes = 0
            for asset in doc.get("source_assets", []):
                if not isinstance(asset, dict):
                    raise SecurityError("invalid_source_asset", "A source profile asset descriptor is invalid", 422)
                try:
                    content = base64.b64decode(asset.get("content_base64", ""), validate=True)
                except (ValueError, TypeError):
                    raise SecurityError("invalid_source_asset", "A source profile asset is not valid Base64", 422) from None
                if not content or len(content) > 2 * 1024 * 1024:
                    raise SecurityError("source_asset_limit", "A source profile asset exceeds the per-file size limit", 413)
                if digest(content) != asset.get("sha256") or len(content) != asset.get("size_bytes"):
                    raise SecurityError("source_asset_integrity", "A source profile asset failed its content integrity check", 422)
                mime = asset.get("mime_type")
                if mime not in {"image/png", "image/jpeg", "image/webp"}:
                    raise SecurityError("source_asset_type", "Only raster background assets can be stored in a migration profile", 422)
                total_asset_bytes += len(content)
                if total_asset_bytes > 12 * 1024 * 1024:
                    raise SecurityError("source_asset_limit", "The source profile exceeds the total asset size limit", 413)
                asset_id = stable_id("source-profile-asset", [profile_id, asset.get("asset_path"), asset.get("sha256")])
                assets.append({"asset_id": asset_id, "asset_path": asset.get("asset_path"), "mime_type": mime,
                               "sha256": asset.get("sha256"), "size_bytes": len(content), "content_base64": base64.b64encode(content).decode("ascii")})
            summary = dict(profile.get("summary") or {})
            record = {
                "profile_id": profile_id, "source_namespace": doc["source_namespace"],
                "source_app": str(profile.get("source_app") or "unknown")[:80],
                "source_version": str(profile.get("source_version") or "")[:40],
                "schema_version": int(profile.get("schema_version") or 0),
                "settings": profile.get("settings") if isinstance(profile.get("settings"), dict) else {},
                "metadata": profile.get("metadata") if isinstance(profile.get("metadata"), dict) else {},
                "summary": summary, "source_sha256": sha, "assets": assets,
            }
            source_profiles.append(record)
            source_profile_summaries.append({"profile_id": profile_id, "source_app": record["source_app"],
                "source_version": record["source_version"], "schema_version": record["schema_version"],
                **summary, "assets": len(assets), "credentials_imported": False})

        if sum(len(doc["cards"]) for _,doc in documents)>5000:
            raise SecurityError("too_many_cards", "One batch supports at most 5000 source cards",413)

        # Existing group IDs/order/visibility are retained; only genuinely new names are appended.
        existing_groups={g["group_id"]:g for g in state["groups"]}
        by_name={}
        for g in state["groups"]:
            by_name.setdefault(normalized_name(g["name"]),[]).append(g)
        incoming_groups={}
        group_refs={}
        for sha,doc in documents:
            for g in doc["groups"]:
                key=normalized_name(g["name"])
                incoming_groups.setdefault(key,[]).append(g)
                group_refs[(sha,doc["source_namespace"],g["source_id"])]=key
        new_groups=[]
        target_groups={}
        next_order=max([g["sort_order"] for g in state["groups"]]+[-1])+1
        sorted_groups=sorted(incoming_groups.items(),key=lambda item:(min(g["sort_order"] for g in item[1]),item[0]))
        for key,items in sorted_groups:
            candidates=by_name.get(key,[])
            if len(candidates)>1:
                selected=choice("group:"+digest(key),"group_match",min(g["name"] for g in items),[{"id":g["group_id"],"label":g["name"]} for g in sorted(candidates,key=lambda g:g["group_id"])])
                target_groups[key]=selected
            elif candidates:
                target_groups[key]=candidates[0]["group_id"]
            else:
                group_id=stable_id("group",key)
                if group_id in existing_groups:
                    original=existing_groups[group_id]
                    selected=choice("renamed_group:"+digest(key),"group_match",min(g["name"] for g in items),[
                        {"id":"preserve","label":"Preserve the existing renamed group: "+original["name"]},
                        {"id":"new","label":"Create a separate group with the source name"}])
                    if selected!="new":
                        target_groups[key]=group_id if selected=="preserve" else None
                        continue
                    suffix=1
                    while group_id in existing_groups or group_id in target_groups.values():
                        group_id=stable_id("group-copy",[key,suffix])
                        suffix+=1
                target_groups[key]=group_id
                new_groups.append({"group_id":group_id,"name":min(g["name"] for g in items),"sort_order":next_order,"visibility":1})
                next_order+=1

        # Embedded icons are cleaned by the existing T05 reader, then referenced by content hash.
        from app.services.navigation_icon_remote import sanitize_icon
        icons_by_hash={}
        for item in state["icons"]:
            icons_by_hash.setdefault(item["sha256"],item["icon_ref"])
        new_icons={}
        records=[]
        builtin=self._builtin_ids()
        for sha,doc in documents:
            embedded={}
            for icon in doc["icons"]:
                try:
                    content,mime=sanitize_icon(base64.b64decode(icon["content_base64"],validate=True),icon["mime_type"])
                except Exception:
                    # One unreadable icon must not block the whole import: the card keeps no icon.
                    warnings.append({"code":"icon_skipped","message":"An embedded icon could not be read and was skipped; the card was imported without it."})
                    continue
                sha_icon=digest(content)
                ref=icons_by_hash.get(sha_icon)
                if ref is None:
                    cache_id=stable_id("icon",sha_icon)
                    ref="cache:"+cache_id
                    icons_by_hash[sha_icon]=ref
                    new_icons[ref]={"cache_id":cache_id,"icon_ref":ref,"mime_type":mime,"sha256":sha_icon,"size_bytes":len(content),"content_base64":base64.b64encode(content).decode("ascii")}
                embedded[icon["icon_ref"]]=ref
            for raw in doc["cards"]:
                record=dict(raw)
                record["source_namespace"]=doc["source_namespace"]
                record["source_key"]=digest([doc["source_namespace"],raw["source_id"]])
                record["file_sha256"]=sha
                group_key=group_refs.get((sha,doc["source_namespace"],raw.get("group_source_id")))
                record["group_id"]=target_groups.get(group_key)
                record["group_name_key"]=group_key or ""
                icon=raw.get("icon_ref")
                if icon in embedded:
                    record["icon_ref"]=embedded[icon]
                elif icon and icon.startswith("builtin:") and icon not in builtin:
                    raise SecurityError("unknown_builtin_icon", "An imported built-in icon is absent from the installed T05 catalog",422)
                elif icon and icon.startswith(("http://","https://")):
                    warnings.append({"code":"remote_icon_reference","message":"A remote icon URL is retained as a reference; no remote image has been downloaded."})
                records.append(record)
        records.sort(key=lambda r:(r["source_key"],digest(r)))
        # Union source identities and exact normalized URLs. Names alone require a visible choice.
        parents=list(range(len(records)))
        def find(i):
            while parents[i]!=i:
                parents[i]=parents[parents[i]]
                i=parents[i]
            return i
        def union(a,b):
            a,b=find(a),find(b)
            if a!=b:
                parents[max(a,b)]=min(a,b)
        identity_index={}
        url_index={}
        for i,r in enumerate(records):
            key=r["source_key"]
            if key in identity_index:
                union(i,identity_index[key])
            identity_index[key]=i
            for field in ("internal_url","external_url"):
                value=r.get(field)
                if value:
                    if value in url_index:
                        union(i,url_index[value])
                    url_index[value]=i
        names={}
        for i,r in enumerate(records):
            names.setdefault((normalized_name(r["title"]),r["group_name_key"]),set()).add(i)
        for name,indices in sorted(names.items()):
            roots={find(i) for i in indices}
            if len(roots)>1:
                keys=sorted({records[i]["source_key"] for i in range(len(records)) if find(i) in roots})
                selected=choice("associate:"+digest(keys),"source_association",name[0],[{"id":"separate","label":"Keep distinct service instances"},{"id":"merge","label":"Treat these source records as the same service"}])
                if selected=="merge":
                    first=min(roots)
                    for other in roots:
                        union(first,other)
        clusters={}
        for i,r in enumerate(records):
            clusters.setdefault(find(i),[]).append(r)
        existing_cards={c["card_id"]:c for c in state["cards"]}
        existing_sources={r["source_key"]:r["card_id"] for r in state["links"]}
        existing_urls={}
        for card in state["cards"]:
            for field in ("internal_url","external_url"):
                value=safe_existing_url(card.get(field))
                if value:
                    existing_urls.setdefault(value,set()).add(card["card_id"])
        targets={}
        explicitly_skipped=0
        for items in clusters.values():
            source_keys=sorted({r["source_key"] for r in items})
            cluster_key=digest(source_keys)
            direct={existing_sources[k] for k in source_keys if k in existing_sources and existing_sources[k] in existing_cards}
            for r in items:
                for field in ("internal_url","external_url"):
                    if r.get(field):
                        direct.update(existing_urls.get(r[field],set()))
            inferred=set()
            if not direct:
                for card in state["cards"]:
                    group=existing_groups.get(card["group_id"],{})
                    group_name=normalized_name(group.get("name",""))
                    if any(normalized_name(card["title"])==normalized_name(r["title"]) and group_name==r["group_name_key"] for r in items):
                        inferred.add(card["card_id"])
            if len(direct)==1:
                target=next(iter(direct))
            elif direct or inferred:
                candidates=direct or inferred
                options=[{"id":cid,"label":existing_cards[cid]["title"]} for cid in sorted(candidates)]
                options.extend([{"id":"new","label":"Create a separate navigation card"},{"id":"skip","label":"Skip these incoming records"}])
                selected=choice("match:"+cluster_key,"card_match",items[0]["title"],options)
                if selected is None:
                    continue
                if selected=="skip":
                    explicitly_skipped+=1
                    continue
                target=stable_id("card",source_keys) if selected=="new" else selected
            else:
                target=stable_id("card",source_keys)
            targets.setdefault(target,[]).extend(items)

        def current_protected(card,field):
            if field in {"title","group_id","icon_ref","desktop_layout_json","mobile_layout_json"}:
                return True
            if field in {"internal_url","external_url"}:
                try:
                    addressing=json.loads(card["settings_json"]).get("addressing",{})
                except (ValueError,TypeError,AttributeError):
                    addressing={}
                return bool(card["manual_lock"]) or card["url_source"]=="manual" or addressing.get(field+"_source")=="manual"
            return False

        operations=[]
        links=[]
        summary={"new":0,"merged":0,"skipped":explicitly_skipped,"conflicts":0,"unsupported_files":len([f for f in batch["files"] if not f["supported"]])}
        items_public=[]
        next_card_order=max([c["sort_order"] for c in state["cards"]]+[-1])+1
        target_order=sorted(targets,key=lambda target:(min(r["sort_order"] for r in targets[target]),target))
        for target in target_order:
            incoming=targets[target]
            existing=existing_cards.get(target)
            updates={}
            fields=["title","group_id","icon_ref","internal_url","external_url"]
            if existing is None:
                fields.extend(["hidden","desktop_layout","mobile_layout"])
            for field in fields:
                values={}
                for r in incoming:
                    value=r.get(field)
                    if value not in (None,"") and value != {}:
                        values[digest(value)]=value
                if not values:
                    continue
                values=dict(sorted(values.items()))
                current=existing.get(field) if existing else None
                normalized_current=safe_existing_url(current) if field in {"internal_url","external_url"} else current
                if existing and current not in (None,"") and all(v==normalized_current for v in values.values()):
                    continue
                if existing and current not in (None,""):
                    protected=current_protected(existing,field)
                    options=[{"id":"keep_current","value":current,"label":"Preserve the current value"}]
                    if not protected:
                        options.extend({"id":"source:"+key,"value":value} for key,value in values.items() if value!=normalized_current)
                    selected=choice("field:"+digest([target,field,current,values]),"field",field,options,protected=protected)
                    if selected and selected!="keep_current":
                        updates[field]=values[selected.removeprefix("source:")]
                elif len(values)==1:
                    updates[field]=next(iter(values.values()))
                else:
                    selected=choice("field:"+digest([target,field,values]),"field",field,[{"id":"source:"+key,"value":value} for key,value in values.items()])
                    if selected:
                        updates[field]=values[selected.removeprefix("source:")]
            if existing is None:
                action="new"
                updates.setdefault("title",incoming[0]["title"])
                updates.setdefault("group_id",None)
                updates.setdefault("hidden",False)
                updates["sort_order"]=next_card_order
                next_card_order+=1
            else:
                action="merge" if updates else "skip"
            summary[{"new":"new","merge":"merged","skip":"skipped"}[action]]+=1
            operations.append({"card_id":target,"action":action,"changes":updates})
            items_public.append({"card_id":target,"action":action,"title":existing["title"] if existing else updates["title"],"changes":updates,"source_keys":sorted({r["source_key"] for r in incoming})})
            for key in sorted({r["source_key"] for r in incoming}):
                sources=[r for r in incoming if r["source_key"]==key]
                links.append({"source_key":key,"source_namespace":sources[0]["source_namespace"],"source_id":sources[0]["source_id"],"card_id":target,"fingerprints":sorted({r["file_sha256"] for r in sources}),"source_metadata":[r.get("source_metadata",{}) for r in sources]})
        unknown=set(decisions)-used
        if unknown:
            raise SecurityError("stale_conflict_choices", "Some decisions refer to an earlier source set; request a fresh preview",409)
        unresolved=[c["id"] for c in conflicts if c["selected"] is None]
        summary["conflicts"]=len(conflicts)
        selected_icons={op["changes"].get("icon_ref") for op in operations}
        icons=[item for ref,item in sorted(new_icons.items()) if ref in selected_icons]
        if sum(i["size_bytes"] for i in state["icons"])+sum(i["size_bytes"] for i in icons)>MAX_CACHE:
            raise SecurityError("icon_cache_full", "The import would exceed the 64 MiB icon budget; current icons were preserved",409)
        referenced_groups={op["changes"].get("group_id") for op in operations}
        new_groups=[g for g in new_groups if g["group_id"] in referenced_groups]
        dedup_warnings={digest(w):w for w in warnings}
        summary["source_profiles"] = len(source_profiles)
        summary["source_profile_assets"] = sum(len(item["assets"]) for item in source_profiles)
        summary["credentials_imported"] = 0
        return {"summary":summary,"items":items_public,"conflicts":conflicts,"unresolved":unresolved,
                "ready":not unresolved and bool(documents),"warnings":[dedup_warnings[k] for k in sorted(dedup_warnings)],
                "ignored_file_sha256":ignored,"source_sha256":sorted(f["sha256"] for f in batch["files"]),
                "source_profile_summaries":source_profile_summaries,"source_profiles":source_profiles,
                "new_groups":new_groups,"new_icons":icons,"operations":operations,"source_links":links}

    def commit(self,preview_id,actor,preview_digest,confirmation):
        self._ensure_schema()
        if confirmation!="IMPORT "+preview_id:
            raise SecurityError("confirmation_required", "Confirm the exact import preview identifier",409)
        # The application DB receipt is authoritative, including retries after a lost HTTP response.
        with self.connection() as c:
            old=c.execute("SELECT * FROM security_import_commits WHERE preview_id=?",(preview_id,)).fetchone()
            if old:
                if old["actor"]!=actor or old["preview_digest"]!=preview_digest:
                    raise SecurityError("receipt_not_found", "No matching import receipt exists for this request",404)
                return {**json.loads(old["receipt_json"]),"replayed":True}
        preview=self.store.preview(preview_id,actor)
        if preview["digest"]!=preview_digest or not preview["plan"]["ready"]:
            raise SecurityError("preview_not_ready", "Resolve every conflict and confirm the current preview digest",409)
        plan=preview["plan"]
        with self.store.connection() as stage_db, self.connection() as c:
            # Lock staged files before the app transaction so concurrent uploads cannot change the approved set.
            stage_db.execute("BEGIN IMMEDIATE")
            c.execute("BEGIN IMMEDIATE")
            committed=False
            try:
                batch=self.store.batch(preview["batch_id"],actor,stage_db)
                if batch["state"]!="staged" or batch["revision"]!=preview["revision"]:
                    raise SecurityError("staging_changed", "The staged source set changed; generate a new preview",409)
                approved=stage_db.execute("SELECT digest,expires_at,revision FROM sc_previews WHERE preview_id=? AND actor=?",(preview_id,actor)).fetchone()
                if approved is None or approved["digest"]!=preview_digest or approved["revision"]!=preview["revision"] or approved["expires_at"]<int(time.time()):
                    raise SecurityError("preview_replaced", "The preview was replaced or expired before commitment; use the current preview",409)
                if digest(self._state(c))!=preview["base_fingerprint"]:
                    raise SecurityError("navigation_changed", "Navigation changed after the preview; generate a new preview",409)
                from .backup import create_app_snapshot
                backup=create_app_snapshot(self.store.data_dir,self.app_db)
                now=int(time.time())
                for group in plan["new_groups"]:
                    c.execute("INSERT INTO navigation_groups(group_id,name,sort_order,visibility,created_at,updated_at) VALUES(?,?,?,?,?,?)",(group["group_id"],group["name"],group["sort_order"],1,now,now))
                for icon in plan["new_icons"]:
                    content=base64.b64decode(icon["content_base64"],validate=True)
                    c.execute("INSERT INTO navigation_icon_cache(cache_id,icon_ref,mime_type,content,metadata_json,sha256,size_bytes,source,created_at,accessed_at) VALUES(?,?,?,?,?,?,?,?,?,?)",(icon["cache_id"],icon["icon_ref"],icon["mime_type"],content,'{}',icon["sha256"],len(content),'import',now,now))
                for operation in plan["operations"]:
                    card_id=operation["card_id"]
                    values=operation["changes"]
                    if operation["action"]=="new":
                        c.execute("""INSERT INTO navigation_cards(card_id,node_id,container_id,card_type,title,group_id,icon_ref,internal_url,external_url,url_source,manual_lock,hidden,sort_order,desktop_layout_json,mobile_layout_json,settings_json,created_at,updated_at)
                                     VALUES(?,'local',NULL,'custom',?,?,?,?,?,'manual',1,?,?,?,?, '{}',?,?)""",(card_id,values["title"],values.get("group_id"),values.get("icon_ref"),values.get("internal_url"),values.get("external_url"),int(values.get("hidden",False)),values["sort_order"],json_bytes(values.get("desktop_layout",{})).decode(),json_bytes(values.get("mobile_layout",{})).decode(),now,now))
                    elif operation["action"]=="merge":
                        allowed={"title","group_id","icon_ref","internal_url","external_url"}
                        if not set(values)<=allowed:
                            raise SecurityError("invalid_plan", "The stored plan contains unsupported updates",503)
                        fields=list(sorted(values))
                        assignments=[name+"=?" for name in fields]
                        params=[values[name] for name in fields]
                        # Use T05's per-address provenance so an imported internal URL does not freeze Lucky's external URL.
                        changed_urls={"internal_url","external_url"}&set(fields)
                        if changed_urls:
                            saved=c.execute("SELECT settings_json FROM navigation_cards WHERE card_id=?",(card_id,)).fetchone()
                            settings=json.loads(saved[0])
                            if not isinstance(settings,dict) or not isinstance(settings.get("addressing",{}),dict):
                                raise SecurityError("invalid_existing_settings", "The existing address settings need repair before this merge",409)
                            addressing=settings.setdefault("addressing",{})
                            for field in changed_urls:
                                addressing[field+"_source"]="manual"
                            encoded_settings=json_bytes(settings)
                            if len(encoded_settings)>16*1024:
                                raise SecurityError("existing_settings_full", "The merged address provenance exceeds the navigation settings limit",409)
                            assignments.append("settings_json=?")
                            params.append(encoded_settings.decode())
                        assignments.append("updated_at=MAX(updated_at+1,?)")
                        params.extend([now,card_id])
                        c.execute("UPDATE navigation_cards SET "+",".join(assignments)+" WHERE card_id=?",params)
                profile_receipts = []
                for profile in plan.get("source_profiles", []):
                    c.execute("""INSERT OR IGNORE INTO security_import_profiles(
                        profile_id,source_namespace,source_app,source_version,schema_version,settings_json,
                        metadata_json,summary_json,source_sha256,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (profile["profile_id"], profile["source_namespace"], profile["source_app"],
                         profile["source_version"], profile["schema_version"], json_bytes(profile["settings"]).decode(),
                         json_bytes(profile["metadata"]).decode(), json_bytes(profile["summary"]).decode(),
                         profile["source_sha256"], now))
                    existing_profile = c.execute("SELECT source_sha256 FROM security_import_profiles WHERE profile_id=?", (profile["profile_id"],)).fetchone()
                    if not existing_profile or existing_profile[0] != profile["source_sha256"]:
                        raise SecurityError("source_profile_conflict", "A migration profile identifier already exists with different source content", 409)
                    for asset in profile["assets"]:
                        content = base64.b64decode(asset["content_base64"], validate=True)
                        if digest(content) != asset["sha256"] or len(content) != asset["size_bytes"]:
                            raise SecurityError("source_asset_integrity", "A migration profile asset failed its content integrity check", 422)
                        c.execute("""INSERT OR IGNORE INTO security_import_assets(
                            asset_id,profile_id,asset_path,mime_type,sha256,size_bytes,content,created_at)
                            VALUES(?,?,?,?,?,?,?,?)""",
                            (asset["asset_id"], profile["profile_id"], asset["asset_path"], asset["mime_type"],
                             asset["sha256"], asset["size_bytes"], content, now))
                        saved_asset = c.execute("SELECT sha256 FROM security_import_assets WHERE asset_id=?", (asset["asset_id"],)).fetchone()
                        if not saved_asset or saved_asset[0] != asset["sha256"]:
                            raise SecurityError("source_asset_conflict", "A migration asset identifier already exists with different content", 409)
                    profile_receipts.append({"profile_id": profile["profile_id"], "source_app": profile["source_app"],
                                             "source_version": profile["source_version"], "assets": len(profile["assets"])})
                for link in plan["source_links"]:
                    c.execute("""INSERT INTO security_import_sources(source_key,source_namespace,source_id,card_id,fingerprints_json,metadata_json,updated_at)
                                 VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_key) DO UPDATE SET card_id=excluded.card_id,fingerprints_json=excluded.fingerprints_json,metadata_json=excluded.metadata_json,updated_at=excluded.updated_at""",(link["source_key"],link["source_namespace"],link["source_id"],link["card_id"],json_bytes(link["fingerprints"]).decode(),json_bytes(link["source_metadata"]).decode(),now))
                receipt={"commit_id":str(uuid.uuid4()),"preview_id":preview_id,"created_at":now,"summary":plan["summary"],"backup":backup,"replayed":False,
                         "source_sha256":plan["source_sha256"],"ignored_file_sha256":plan["ignored_file_sha256"],
                          "source_profiles":profile_receipts,
                         "conflict_choices":{item["id"]:item["selected"] for item in plan["conflicts"]}}
                c.execute("INSERT INTO security_import_commits VALUES(?,?,?,?,?,?)",(preview_id,preview_digest,receipt["commit_id"],actor,now,json_bytes(receipt).decode()))
                c.commit()
                committed=True
                stage_db.execute("UPDATE sc_batches SET state='committed' WHERE batch_id=?",(preview["batch_id"],))
                stage_db.commit()
            except Exception:
                c.rollback()
                stage_db.rollback()
                if committed:
                    # The durable app DB receipt prevents a retry from applying the same plan twice.
                    receipt["staging_status_pending"]=True
                else:
                    raise
        try:
            self.store.audit(actor=actor,role="admin",action="navigation.import.commit",target=receipt["commit_id"],result="succeeded",detail={"scope":"transaction","preview_id":preview_id,"commit_id":receipt["commit_id"],"backup_id":receipt["backup"]["backup_id"],**plan["summary"]})
        except Exception:
            receipt["audit_status"]="receipt_retained_in_app_db"
        return receipt

    def take_credentials(self, preview_id, actor):
        """Return the Docker-Panel credentials staged with this committed preview and
        remove them from the staged documents, so they are used at most once."""
        preview = self.store.preview(preview_id, actor)
        batch = self.store.files(preview["batch_id"], actor, documents=True)
        collected = {"integrations": [], "lucky": []}
        with self.store.connection() as stage_db:
            stage_db.execute("BEGIN IMMEDIATE")
            for item in batch["files"]:
                parsed = item.get("parsed") or {}
                changed = False
                for doc in parsed.get("documents", []):
                    private = doc.pop("private_credentials", None)
                    if isinstance(private, dict):
                        changed = True
                        for kind in collected:
                            collected[kind].extend(entry for entry in private.get(kind, []) if isinstance(entry, dict))
                if changed:
                    stage_db.execute("UPDATE sc_files SET document_encrypted=? WHERE file_id=?", (self.store.vault.seal(parsed), item["file_id"]))
            stage_db.commit()
        return collected

    def discard_credentials(self, preview_id, actor):
        try:
            self.take_credentials(preview_id, actor)
        except SecurityError:
            pass

    def bind_integrations(self, mapping):
        """Point imported Docker-Panel cards at the integration instances created for them."""
        from .docker_panel import NAMESPACE
        if not mapping:
            return 0
        self._ensure_schema()
        bound = 0
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute("SELECT s.card_id,s.metadata_json,n.settings_json FROM security_import_sources s JOIN navigation_cards n ON n.card_id=s.card_id WHERE s.source_namespace=?", (NAMESPACE,)).fetchall()
            for row in rows:
                try:
                    metadata = json.loads(row["metadata_json"])
                    settings = json.loads(row["settings_json"] or "{}")
                except ValueError:
                    continue
                source_ids = [entry.get("docker_panel", {}).get("integration_id") for entry in metadata if isinstance(entry, dict)]
                target = next((mapping[item] for item in source_ids if item in mapping), None)
                if not target or not isinstance(settings, dict) or settings.get("integration_instance_id"):
                    continue
                settings["integration_instance_id"] = target
                c.execute("UPDATE navigation_cards SET settings_json=?,updated_at=MAX(updated_at+1,?) WHERE card_id=?", (json_bytes(settings).decode(), int(time.time()), row["card_id"]))
                bound += 1
            c.commit()
        return bound

    def list_profiles(self, actor):
        self._ensure_schema()
        with self.connection() as c:
            rows = c.execute("SELECT profile_id,source_app,source_version,schema_version,summary_json,source_sha256,created_at FROM security_import_profiles ORDER BY created_at DESC,profile_id").fetchall()
            items = []
            for row in rows:
                summary = json.loads(row["summary_json"] or "{}")
                asset_count = c.execute("SELECT COUNT(*) FROM security_import_assets WHERE profile_id=?", (row["profile_id"],)).fetchone()[0]
                items.append({"profile_id": row["profile_id"], "source_app": row["source_app"],
                              "source_version": row["source_version"], "schema_version": row["schema_version"],
                              "summary": summary, "asset_count": asset_count,
                              "source_sha256": row["source_sha256"], "created_at": row["created_at"],
                              "credentials_imported": False, "appearance_applied": False})
        return {"items": items, "count": len(items)}

    def get_profile(self, profile_id, actor):
        self._ensure_schema()
        with self.connection() as c:
            row = c.execute("SELECT * FROM security_import_profiles WHERE profile_id=?", (profile_id,)).fetchone()
            if row is None:
                raise SecurityError("source_profile_not_found", "The migration profile was not found", 404)
            assets = c.execute("SELECT asset_id,asset_path,mime_type,sha256,size_bytes FROM security_import_assets WHERE profile_id=? ORDER BY asset_path", (profile_id,)).fetchall()
        return {"profile_id": row["profile_id"], "source_namespace": row["source_namespace"],
                "source_app": row["source_app"], "source_version": row["source_version"],
                "schema_version": row["schema_version"], "settings": json.loads(row["settings_json"] or "{}"),
                "metadata": json.loads(row["metadata_json"] or "{}"), "summary": json.loads(row["summary_json"] or "{}"),
                "source_sha256": row["source_sha256"], "created_at": row["created_at"],
                "assets": [dict(item) for item in assets], "credentials_imported": False,
                "appearance_applied": False}

    def get_profile_asset(self, profile_id, asset_id, actor):
        self._ensure_schema()
        with self.connection() as c:
            row = c.execute("SELECT asset_path,mime_type,sha256,size_bytes,content FROM security_import_assets WHERE profile_id=? AND asset_id=?", (profile_id, asset_id)).fetchone()
        if row is None:
            raise SecurityError("source_profile_asset_not_found", "The migration profile asset was not found", 404)
        return dict(row)

    def export_navigation(self,actor):
        self._ensure_schema()
        with self.connection() as c:
            c.execute("BEGIN")
            state=self._state(c)
            icon_rows={r["icon_ref"]:dict(r) for r in c.execute("SELECT * FROM navigation_icon_cache")}
            c.commit()
        groups=[{"source_id":g["group_id"],"name":g["name"],"sort_order":g["sort_order"]} for g in state["groups"]]
        icons={}
        cards=[]
        warnings=[]
        for card in state["cards"]:
            out={"source_id":card["card_id"],"title":card["title"],"group_source_id":card["group_id"],"sort_order":card["sort_order"],"hidden":bool(card["hidden"])}
            for field in ("internal_url","external_url"):
                try:
                    out[field]=normalized_url(card[field])
                except SecurityError:
                    out[field]=None
                    warnings.append({"code":"url_omitted","card_id":card["card_id"],"field":field})
            icon=card["icon_ref"]
            if icon in icon_rows:
                row=icon_rows[icon]
                icons[icon]={"icon_ref":icon,"mime_type":row["mime_type"],"content_base64":base64.b64encode(row["content"]).decode("ascii")}
                out["icon_ref"]=icon
            elif icon and icon.startswith("builtin:"):
                out["icon_ref"]=icon
            else:
                out["icon_ref"]=safe_existing_url(icon)
                if icon and out["icon_ref"] is None:
                    warnings.append({"code":"icon_omitted","card_id":card["card_id"]})
            for field in ("desktop_layout","mobile_layout"):
                try:
                    value=json.loads(card[field+"_json"])
                except (ValueError,TypeError):
                    value={}
                out[field]=value
            cards.append(out)
        result={"format":"qnap-monitoring.navigation","schema_version":1,"source_namespace":"qnap:"+self.store.installation_id(),"groups":groups,"cards":cards,"icons":[icons[k] for k in sorted(icons)],"warnings":warnings}
        # Enforce the actual interchange contract before returning a portable file, including layout secret exclusions.
        encoded=json_bytes(result)
        parse_upload("navigation.json",encoded)
        self.store.audit(actor=actor,role="admin",action="navigation.export",result="succeeded",detail={"scope":"navigation"})
        return result
