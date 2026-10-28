// Jrector Link — lado do Premiere (ExtendScript). Lê a sequência ativa e importa a timeline cortada.

function acJson(v) {
    if (v === null || v === undefined) return "null";
    var t = typeof v;
    if (t === "number") return isFinite(v) ? String(v) : "null";
    if (t === "boolean") return String(v);
    if (t === "string") {
        return '"' + v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "\\r")
            .replace(/\t/g, "\\t") + '"';
    }
    if (v instanceof Array) {
        var a = [];
        for (var i = 0; i < v.length; i++) a.push(acJson(v[i]));
        return "[" + a.join(",") + "]";
    }
    var p = [];
    for (var k in v) {
        if (v.hasOwnProperty(k)) p.push(acJson(k) + ":" + acJson(v[k]));
    }
    return "{" + p.join(",") + "}";
}

function acCollect(tracks, kind, out) {
    for (var t = 0; t < tracks.numTracks; t++) {
        var track = tracks[t];
        for (var c = 0; c < track.clips.numItems; c++) {
            var clip = track.clips[c];
            var path = "";
            try {
                if (clip.projectItem) path = clip.projectItem.getMediaPath();
            } catch (e) { path = ""; }
            var item = {};
            item["kind"] = kind;
            item["track"] = t;
            item["name"] = clip.name;
            item["path"] = path;
            item["start"] = clip.start.seconds;
            item["end"] = clip.end.seconds;
            item["in"] = clip.inPoint.seconds;
            item["out"] = clip.outPoint.seconds;
            var selected = false;
            try { selected = clip.isSelected(); } catch (se) {}
            item["selected"] = selected;   // aba Color: a prévia usa o clipe selecionado
            out.push(item);
        }
    }
}

function autocutState() {
    try {
        if (!app.project) return acJson({ ok: false, error: "sem projeto" });
        var seq = app.project.activeSequence;
        if (!seq) return acJson({ ok: true, project: app.project.name, path: app.project.path, sequence: null, clips: [] });
        var clips = [];
        acCollect(seq.videoTracks, "video", clips);
        acCollect(seq.audioTracks, "audio", clips);
        return acJson({
            ok: true, project: app.project.name, path: app.project.path, sequence: seq.name, id: seq.sequenceID,
            fps: 254016000000 / Number(seq.timebase), clips: clips
        });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

function acFindBin(parent, name) {
    for (var i = 0; i < parent.children.numItems; i++) {
        var child = parent.children[i];
        if (child.type === ProjectItemType.BIN && child.name === name) return child;
    }
    return parent.createBin(name);
}

function autocutImportFiles(paths, binName) {
    try {
        if (!app.project) return acJson({ ok: false, error: "Nenhum projeto aberto no Premiere." });
        var bin = acFindBin(app.project.rootItem, binName);
        var ok = app.project.importFiles(paths, true, bin, false);
        return acJson({ ok: ok, bin: bin.name, count: paths.length });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

function autocutImportXml(path) {
    try {
        var before = {};
        for (var i = 0; i < app.project.sequences.numSequences; i++) {
            before[app.project.sequences[i].sequenceID] = true;
        }
        var ok = app.project.importFiles([path], true, app.project.rootItem, false);
        for (var j = 0; j < app.project.sequences.numSequences; j++) {
            var s = app.project.sequences[j];
            if (!before[s.sequenceID]) {
                app.project.openSequence(s.sequenceID);
                return acJson({ ok: true, sequence: s.name });
            }
        }
        return acJson({ ok: false, error: ok ? "Nenhuma sequência nova foi criada." : "O Premiere recusou o XML." });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// ---------- AutoCut Finder: efeitos e presets ----------

function acList(list) {
    var out = [];
    if (!list) return out;
    for (var i = 0; i < list.length; i++) out.push(String(list[i]));
    return out;
}

function autocutListEffects() {
    try {
        app.enableQE();
        return acJson({
            ok: true,
            video: acList(qe.project.getVideoEffectList()),
            audio: acList(qe.project.getAudioEffectList()),
            vtrans: acList(qe.project.getVideoTransitionList()),
            atrans: acList(qe.project.getAudioTransitionList())
        });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// clipes selecionados na timeline: item do DOM, tipo (Video/Audio) e índice da trilha
function acSelection() {
    var seq = app.project.activeSequence;
    if (!seq) return [];
    var sel = seq.getSelection();
    var out = [];
    for (var i = 0; i < sel.length; i++) {
        var it = sel[i];
        var tracks = it.mediaType === "Video" ? seq.videoTracks : seq.audioTracks;
        var ti = -1;
        for (var t = 0; t < tracks.numTracks && ti < 0; t++) {
            var tr = tracks[t];
            for (var c = 0; c < tr.clips.numItems; c++) {
                if (tr.clips[c].nodeId === it.nodeId) { ti = t; break; }
            }
        }
        if (ti >= 0) out.push({ item: it, kind: it.mediaType, track: ti });
    }
    return out;
}

// o mesmo clipe no QE (onde dá para adicionar efeitos), achado pelo início na timeline
function acQeItem(qseq, s) {
    var tr = s.kind === "Video" ? qseq.getVideoTrackAt(s.track) : qseq.getAudioTrackAt(s.track);
    var start = Number(s.item.start.ticks);
    for (var i = 0; i < tr.numItems; i++) {
        var q = tr.getItemAt(i);
        if (q && q.type !== "Empty" && Math.abs(Number(q.start.ticks) - start) < 2) return q;
    }
    return null;
}

// efeito do catálogo do Premiere pelo nome. A lista é pedida antes de propósito: sem isso o Premiere às vezes
// devolve um efeito de áudio "incompleto" e o addAudioEffect falha com "Unknown error exception".
function acLookupEffect(kind, name) {
    app.enableQE();
    if (kind === "audio") { qe.project.getAudioEffectList(); return qe.project.getAudioEffectByName(name); }
    if (kind === "vtrans") { qe.project.getVideoTransitionList(); return qe.project.getVideoTransitionByName(name); }
    if (kind === "atrans") { qe.project.getAudioTransitionList(); return qe.project.getAudioTransitionByName(name); }
    qe.project.getVideoEffectList();
    return qe.project.getVideoEffectByName(name);
}

function autocutApplyEffect(kind, name) {
    try {
        app.enableQE();
        var qseq = qe.project.getActiveSequence();
        if (!qseq) return acJson({ ok: false, error: "Nenhuma sequência aberta." });
        var sel = acSelection();
        if (!sel.length) return acJson({ ok: false, error: "Selecione um clipe na timeline." });
        var fx = acLookupEffect(kind, name);
        if (!fx) return acJson({ ok: false, error: "Efeito não encontrado: " + name });
        var wantVideo = kind === "video" || kind === "vtrans";
        var n = 0, lastItem = null, lastBefore = null;
        for (var i = 0; i < sel.length; i++) {
            if ((sel[i].kind === "Video") !== wantVideo) continue;
            var q = acQeItem(qseq, sel[i]);
            if (!q) continue;
            if (kind === "video") lastBefore = acSignatures(sel[i].item);   // só os de vídeo precisam aprender o nome
            var countBefore = sel[i].item.components.numItems;
            if (kind === "video") q.addVideoEffect(fx);
            else if (kind === "audio") q.addAudioEffect(fx);
            else q.addTransition(fx, true);   // transição no início do clipe
            var isFx = kind === "video" || kind === "audio";
            if (isFx && sel[i].item.components.numItems <= countBefore) continue;   // o Premiere não pôs: não conta
            n++;
            lastItem = sel[i].item;
        }
        if (!n) return acJson({ ok: false, error: wantVideo ? "Selecione um clipe de vídeo." : "Selecione um clipe de áudio." });
        // nome interno do efeito adicionado: o Finder aprende a ligação nome traduzido <-> MatchName
        var match = "";
        if (kind === "video" && lastItem && lastBefore) {
            try {
                var added = acNewComponent(lastItem, lastBefore);
                if (added) match = added.matchName;
            } catch (le) { }   // aprender o nome é bônus: nunca derruba a aplicação
        }
        return acJson({ ok: true, count: n, matchName: match });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// quantos efeitos de cada tipo (MatchName) o clipe tem
function acMatchCounts(item) {
    var m = {};
    for (var i = 0; i < item.components.numItems; i++) {
        var n = item.components[i].matchName;
        m[n] = (m[n] || 0) + 1;
    }
    return m;
}

// "impressão" de um efeito: os valores de todos os parâmetros (e se estão animados)
function acSignature(comp) {
    var sig = "";
    try {
        sig = comp.matchName + "#";
        var n = comp.properties.numItems;
        // efeitos de áudio com muitos parâmetros (ex.: Reverberação de estúdio) têm valores que o Premiere não
        // deixa ler: só os primeiros entram na impressão, e qualquer erro vira "?"
        for (var i = 0; i < n && i < 12; i++) {
            try {
                var prop = comp.properties[i];
                var v = prop.getValue();
                sig += (typeof v === "number" || typeof v === "boolean") ? String(v) : (v instanceof Array ? v.join(",") : "o");
                if (prop.isTimeVarying()) sig += "*";
            } catch (e) { sig += "?"; }
            sig += "|";
        }
    } catch (e2) { sig += "!"; }
    return sig;
}

function acSignatures(item) {
    var out = [];
    for (var i = 0; i < item.components.numItems; i++) out.push(acSignature(item.components[i]));
    return out;
}

// o efeito que acabou de entrar. O Premiere pode inseri-lo no meio da lista (antes do efeito selecionado),
// e pode já existir outro com o mesmo nome: por isso compara as impressões de antes e de depois.
function acNewComponent(item, beforeSigs, wanted) {
    var pool = beforeSigs.slice(0);
    var candidate = null, fallback = null;
    for (var i = 0; i < item.components.numItems; i++) {
        var comp = item.components[i];
        if (wanted && comp.matchName !== wanted) continue;
        fallback = comp;
        var sig = acSignature(comp);
        var found = -1;
        for (var k = 0; k < pool.length; k++) if (pool[k] === sig) { found = k; break; }
        if (found >= 0) pool.splice(found, 1);   // já existia antes
        else candidate = comp;
    }
    return candidate || (item.components.numItems > beforeSigs.length ? fallback : null);
}

function acFindComponent(item, matchName) {
    for (var i = 0; i < item.components.numItems; i++) {
        if (item.components[i].matchName === matchName) return item.components[i];
    }
    return null;
}

// tempo de um keyframe do preset no clipe: preso ao início (1), ao fim (2) ou proporcional (0)
function acKeyTime(item, p, ticks) {
    var TPS = 254016000000;
    var t = new Time();
    var inS = item.inPoint.seconds, outS = item.outPoint.seconds;
    if (p.type === 2) t.seconds = outS - (p.anchorOut - ticks) / TPS;
    else if (p.type === 0 && p.anchorOut > p.anchorIn) t.seconds = inS + (ticks - p.anchorIn) / (p.anchorOut - p.anchorIn) * (outS - inS);
    else t.seconds = inS + (ticks - p.anchorIn) / TPS;
    return t;
}

// p = {type, anchorIn, anchorOut, components: [{matchName, qeName, intrinsic, params: [{index, value, keys: [[ticks, valor], ...]}]}]}
function autocutApplyPreset(p) {
    try {
        app.enableQE();
        var qseq = qe.project.getActiveSequence();
        if (!qseq) return acJson({ ok: false, error: "Nenhuma sequência aberta." });
        var sel = acSelection();
        var clips = 0, missing = [], skipped = 0;
        for (var i = 0; i < sel.length; i++) {
            var s = sel[i];
            if (s.kind !== "Video") continue;
            var q = acQeItem(qseq, s);
            for (var c = 0; c < p.components.length; c++) {
                var comp = p.components[c];
                var dom = null;
                if (comp.intrinsic) {
                    dom = acFindComponent(s.item, comp.matchName);
                } else {
                    var fx = comp.qeName ? acLookupEffect("video", comp.qeName) : null;
                    if (!fx || !q) { missing.push(comp.qeName || comp.matchName); continue; }
                    var before = acSignatures(s.item);
                    q.addVideoEffect(fx);
                    dom = acNewComponent(s.item, before, comp.matchName);
                    if (!dom) { missing.push((comp.qeName || comp.matchName) + " (efeito diferente do esperado)"); continue; }
                }
                if (!dom) continue;
                for (var k = 0; k < comp.params.length; k++) {
                    var prm = comp.params[k];
                    var prop = dom.properties[prm.index];
                    if (!prop) { skipped++; continue; }
                    try {
                        if (prm.keys && prm.keys.length) {
                            prop.setTimeVarying(true);
                            for (var j = 0; j < prm.keys.length; j++) {
                                var t = acKeyTime(s.item, p, prm.keys[j][0]);
                                prop.addKey(t);
                                prop.setValueAtKey(t, prm.keys[j][1], true);
                            }
                        } else if (prm.value !== null) {
                            prop.setValue(prm.value, true);
                        }
                    } catch (pe) { skipped++; }
                }
            }
            clips++;
        }
        if (!clips) return acJson({ ok: false, error: "Selecione um clipe de vídeo na timeline." });
        return acJson({ ok: true, count: clips, missing: missing, skipped: skipped });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// diagnóstico somente leitura: informa o que a API do Premiere expõe no clipe selecionado (não altera nada)
function autocutProbe() {
    try {
        app.enableQE();
        var out = { qe: typeof qe !== "undefined", selection: 0 };
        var qseq = qe.project.getActiveSequence();
        var sel = acSelection();
        out.selection = sel.length;
        if (sel.length) {
            var s = sel[0];
            out.kind = s.kind;
            out.track = s.track;
            out.domStartTicks = String(s.item.start.ticks);
            var q = acQeItem(qseq, s);
            out.qeFound = !!q;
            if (q) {
                out.qeType = String(q.type);
                out.qeStartTicks = String(q.start.ticks);
                out.qeHasAddVideoEffect = typeof q.addVideoEffect === "function";
                out.qeHasAddTransition = typeof q.addTransition === "function";
            }
            var comps = [];
            for (var i = 0; i < s.item.components.numItems; i++) {
                var comp = s.item.components[i];
                comps.push(comp.matchName + " = " + comp.displayName + " (" + comp.properties.numItems + " params)");
            }
            out.components = comps;
            if (s.item.components.numItems) {
                var p0 = s.item.components[0].properties[0];
                out.keyApi = { addKey: typeof p0.addKey === "function", setValueAtKey: typeof p0.setValueAtKey === "function",
                               setTimeVarying: typeof p0.setTimeVarying === "function" };
            }
        }
        return acJson({ ok: true, probe: out });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// ---------- Autocut: corta direto na sequência ativa ----------
// job = { sequenceId, ranges: [[início, fim] em segundos da sequência], mode: remove|gap|disable|mute,
//         backup: bool, xfade: { audio: bool, video: bool, frames: n } }
var AC_TICKS = 254016000000;
var AC_BACKUP = "Autocut backup - ";

function acTimecode(seq, ticks) {
    var tb = Number(seq.timebase);
    var fr = new Time(); fr.ticks = String(tb);
    var t = new Time(); t.ticks = String(Math.round(ticks / tb) * tb);
    var fmt = 100;
    try { fmt = seq.getSettings().videoDisplayFormat; } catch (e) {}
    return t.getFormatted(fr, fmt);
}

function acFramesTimecode(frames, tb) {
    var fps = Math.round(AC_TICKS / tb);
    function pad(v) { return v < 10 ? "0" + v : String(v); }
    return pad(Math.floor(frames / (fps * 3600))) + ":" + pad(Math.floor(frames / (fps * 60)) % 60) + ":" +
        pad(Math.floor(frames / fps) % 60) + ":" + pad(frames % fps);
}

// a transição padrão pelo nome que o Premiere usa no idioma dele (ex.: "Potência constante")
function acTransition(video) {
    var wanted = video ? /cross dissolve|dissolu..o cruzada|dissolver cruzado/i : /constant power|pot.ncia constante/i;
    var list = [];
    try { list = video ? qe.project.getVideoTransitionList() : qe.project.getAudioTransitionList(); } catch (e) {}
    var name = "";
    for (var i = 0; i < list.length; i++) {
        if (wanted.test(String(list[i]))) { name = String(list[i]); break; }
    }
    if (!name && list.length) name = String(list[0]);
    if (!name) return null;
    try {
        return video ? qe.project.getVideoTransitionByName(name) : qe.project.getAudioTransitionByName(name);
    } catch (e2) {
        return null;
    }
}

function acSequenceById(id) {
    for (var i = 0; i < app.project.sequences.numSequences; i++) {
        if (String(app.project.sequences[i].sequenceID) === String(id)) return app.project.sequences[i];
    }
    return null;
}

// cópia da sequência dentro da pasta "Jrector" do projeto; devolve o nome (ou "" se não conseguiu)
function acBackup(seq) {
    var before = {};
    for (var i = 0; i < app.project.sequences.numSequences; i++) before[String(app.project.sequences[i].sequenceID)] = true;
    seq.clone();
    var copy = null;
    for (var j = 0; j < app.project.sequences.numSequences; j++) {
        if (!before[String(app.project.sequences[j].sequenceID)]) { copy = app.project.sequences[j]; break; }
    }
    if (!copy) return "";
    var base = seq.name;
    while (base.indexOf(AC_BACKUP) === 0) base = base.substring(AC_BACKUP.length);
    var name = AC_BACKUP + base;
    try { copy.name = name; } catch (e) { name = copy.name; }
    try { copy.projectItem.moveBin(acFindBin(app.project.rootItem, "Jrector")); } catch (e2) {}
    return name;
}

function autocutCutInPlace(job) {
    try {
        var seq = app.project.activeSequence;
        if (!seq) return acJson({ ok: false, error: "Nenhuma sequência aberta no Premiere." });
        var seqId = String(seq.sequenceID);
        if (job.sequenceId && seqId !== String(job.sequenceId))
            return acJson({ ok: false, error: "A sequência ativa mudou. Confira a timeline e aplique de novo." });
        var mode = job.mode || "remove";

        // backup primeiro; depois volta para a sequência original e pega tudo de novo
        // (o Premiere pode abrir a cópia, e aí os cortes iriam parar nela)
        var backupName = "";
        if (job.backup) {
            backupName = acBackup(seq);
            if (!backupName) return acJson({ ok: false, error: "O Premiere não criou o backup da sequência; nada foi cortado." });
            app.project.openSequence(seqId);
            seq = acSequenceById(seqId);
            if (!seq || !app.project.activeSequence || String(app.project.activeSequence.sequenceID) !== seqId)
                return acJson({ ok: false, error: "Backup criado (" + backupName + "), mas não consegui voltar para a sequência original. Nada foi cortado." });
        }
        app.enableQE();
        var qseq = qe.project.getActiveSequence();
        var tb = Number(seq.timebase), tol = tb / 2;

        // trechos presos aos frames da sequência: vídeo e áudio cortam no mesmo ponto e nada sai de sincronia
        var ranges = [];
        for (var i = 0; i < job.ranges.length; i++) {
            var s = Math.round(job.ranges[i][0] * AC_TICKS / tb) * tb;
            var e = Math.round(job.ranges[i][1] * AC_TICKS / tb) * tb;
            if (e <= s) continue;
            if (ranges.length && s <= ranges[ranges.length - 1].end) {
                ranges[ranges.length - 1].end = Math.max(e, ranges[ranges.length - 1].end);
            } else {
                ranges.push({ start: s, end: e });
            }
        }
        if (!ranges.length) return acJson({ ok: true, sequence: seq.name, ranges: 0, seconds: 0, backup: backupName, transitions: 0 });

        var tracks = [];
        if (mode !== "mute") {
            for (var v = 0; v < seq.videoTracks.numTracks; v++)
                tracks.push({ video: true, n: v + 1, dom: seq.videoTracks[v], qe: qseq.getVideoTrackAt(v) });
        }
        for (var a = 0; a < seq.audioTracks.numTracks; a++)
            tracks.push({ video: false, n: a + 1, dom: seq.audioTracks[a], qe: qseq.getAudioTrackAt(a) });

        function touches(c) {
            var cs = Number(c.start.ticks), ce = Number(c.end.ticks);
            for (var r = 0; r < ranges.length; r++)
                if (cs < ranges[r].end - tol && ce > ranges[r].start + tol) return true;
            return false;
        }
        // trilha travada com clipe no meio dos cortes: não mexe em nada (senão sai de sincronia)
        for (var t = 0; t < tracks.length; t++) {
            var locked = false;
            try { locked = tracks[t].dom.isLocked(); } catch (le) {}
            if (!locked) continue;
            for (var c0 = 0; c0 < tracks[t].dom.clips.numItems; c0++) {
                if (touches(tracks[t].dom.clips[c0]))
                    return acJson({ ok: false, error: "Destrave a trilha " + (tracks[t].video ? "V" : "A") + tracks[t].n +
                        " (cadeado) para aplicar os cortes. Nada foi cortado." });
            }
        }

        // navalha em cada borda dos trechos, só nas trilhas que têm clipe atravessando o ponto
        var cuts = [];
        for (var r1 = 0; r1 < ranges.length; r1++) cuts.push(ranges[r1].start, ranges[r1].end);
        for (var k = 0; k < cuts.length; k++) {
            var tc = acTimecode(seq, cuts[k]);
            for (var t1 = 0; t1 < tracks.length; t1++) {
                var dom = tracks[t1].dom, spans = false;
                for (var c1 = 0; c1 < dom.clips.numItems; c1++) {
                    var cl = dom.clips[c1];
                    if (Number(cl.start.ticks) < cuts[k] - tol && Number(cl.end.ticks) > cuts[k] + tol) { spans = true; break; }
                }
                if (spans) tracks[t1].qe.razor(tc);
            }
        }

        // pedaços dentro dos trechos: somem, ficam desativados ou mudos; o resto anda para a esquerda
        var removeList = [], moveList = [];
        for (var t2 = 0; t2 < tracks.length; t2++) {
            var d2 = tracks[t2].dom;
            for (var c2 = 0; c2 < d2.clips.numItems; c2++) {
                var it = d2.clips[c2], st = Number(it.start.ticks), en = Number(it.end.ticks), inside = false, shift = 0;
                for (var r2 = 0; r2 < ranges.length; r2++) {
                    if (st >= ranges[r2].start - tol && en <= ranges[r2].end + tol) { inside = true; break; }
                    if (ranges[r2].end <= st + tol) shift += ranges[r2].end - ranges[r2].start;
                }
                if (inside) removeList.push(it);
                else if (shift > 0 && mode === "remove") moveList.push({ item: it, start: st, shift: shift });
            }
        }
        if (!removeList.length)
            return acJson({ ok: false, error: "Os cortes não pegaram na sequência “" + seq.name + "” (nenhum trecho foi separado)." });
        for (var x = 0; x < removeList.length; x++) {
            if (mode === "disable" || mode === "mute") removeList[x].disabled = true;
            else removeList[x].remove(false, false);
        }
        moveList.sort(function (p1, p2) { return p1.start - p2.start; });
        for (var m = 0; m < moveList.length; m++) {
            var delta = new Time();
            delta.ticks = String(-moveList[m].shift);
            moveList[m].item.move(delta);
        }

        // crossfade em cada emenda nova
        var added = 0, xfError = "", xf = job.xfade || {};
        if (mode === "remove" && xf.frames > 0 && (xf.audio || xf.video)) {
            var points = [], gone = 0;
            for (var r3 = 0; r3 < ranges.length; r3++) {
                points.push(ranges[r3].start - gone);
                gone += ranges[r3].end - ranges[r3].start;
            }
            var dur = acFramesTimecode(xf.frames, tb);
            for (var t3 = 0; t3 < tracks.length; t3++) {
                var isVideo = tracks[t3].video;
                if ((isVideo && !xf.video) || (!isVideo && !xf.audio)) continue;
                var fx = acTransition(isVideo);
                if (!fx) { xfError = "transição padrão não encontrada"; continue; }
                var qt = tracks[t3].qe;
                for (var p = 0; p < points.length; p++) {
                    var prevEnds = false, target = null;
                    for (var n = 0; n < qt.numItems; n++) {
                        var q = qt.getItemAt(n);
                        if (!q || q.type === "Empty") continue;
                        if (Math.abs(Number(q.end.ticks) - points[p]) < tol) prevEnds = true;
                        if (Math.abs(Number(q.start.ticks) - points[p]) < tol) target = q;
                    }
                    if (!target || !prevEnds) continue;
                    try { target.addTransition(fx, true, dur, "0", 0.5, false, true); added++; }
                    catch (te) { if (!xfError) xfError = String(te); }
                }
            }
        }
        var removed = 0;
        for (var r4 = 0; r4 < ranges.length; r4++) removed += ranges[r4].end - ranges[r4].start;
        return acJson({ ok: true, sequence: seq.name, ranges: ranges.length, seconds: removed / AC_TICKS,
                        backup: backupName, transitions: added, transitionError: xfError });
    } catch (err) {
        return acJson({ ok: false, error: String(err) });
    }
}

// ---------- CapMarker: marcadores de intervalo para os capítulos ----------
// job = { sequenceId, markers: [{ start, end, name, comment, color? }] em segundos, color: 0–7 (padrão) }
var AC_CAPTAG = "[CapMarker]";

function autocutSetMarkers(job) {
    try {
        var seq = app.project.activeSequence;
        if (!seq) return acJson({ ok: false, error: "Nenhuma sequência aberta no Premiere." });
        if (job.sequenceId && String(seq.sequenceID) !== String(job.sequenceId))
            return acJson({ ok: false, error: "A sequência ativa mudou. Analise de novo." });
        var ms = seq.markers, removed = 0;
        // tira os capítulos marcados antes pelo CapMarker (os outros marcadores ficam)
        var m = ms.getFirstMarker();
        while (m) {
            var next = ms.getNextMarker(m);
            if (String(m.comments || "").indexOf(AC_CAPTAG) === 0) { ms.deleteMarker(m); removed++; }
            m = next;
        }
        var tb = Number(seq.timebase), added = 0;
        for (var i = 0; i < job.markers.length; i++) {
            var c = job.markers[i];
            var s = Math.round(c.start * AC_TICKS / tb) * tb / AC_TICKS;
            var e = Math.round(c.end * AC_TICKS / tb) * tb / AC_TICKS;
            var mk = ms.createMarker(s);
            if (!mk) continue;
            if (e > s) {
                try { mk.end = e; } catch (ee) {}
            }
            mk.name = c.name;
            mk.comments = AC_CAPTAG + (c.comment ? " " + c.comment : "");
            try { mk.setColorByIndex(c.color !== undefined ? c.color : (job.color || 0)); } catch (ce) {}
            added++;
        }
        return acJson({ ok: true, sequence: seq.name, added: added, removed: removed });
    } catch (err) {
        return acJson({ ok: false, error: String(err) });
    }
}

// ---------- Color: Lumetri nos clipes para receber o LUT do DaVinci ----------
// O script não carrega um arquivo LUT no Lumetri (o caminho entra, mas a imagem não muda). Com job.lut, o caminho
// vai no parâmetro do LUT de entrada como marca e o projeto é salvo: o Jrector fecha o projeto, grava o LUT no
// .prproj (prproj_lut.py) e reabre. Sem job.lut, só entra o efeito (o LUT o usuário escolhe em Procurar…).
// O nome do efeito muda com o idioma do Premiere: tenta os conhecidos e confere pelo matchName.
var AC_LUMETRI = "AE.ADBE Lumetri";
var AC_LUMETRI_NAMES = ["Lumetri Color", "Cor de Lumetri", "Cor Lumetri", "Color de Lumetri", "Color Lumetri",
                        "Lumetri-Farbe", "Couleur Lumetri", "Colore Lumetri"];
var acLumetriName = null;

function autocutLumetriForLut(job) {
    try {
        app.enableQE();
        var qseq = qe.project.getActiveSequence();
        if (!qseq) return acJson({ ok: false, error: "Nenhuma sequência aberta no Premiere." });
        var sel = acSelection(), added = 0, existed = 0, clips = 0, marked = 0;
        for (var i = 0; i < sel.length; i++) {
            if (sel[i].kind !== "Video") continue;
            clips++;
            var item = sel[i].item;
            var comp = acFindComponent(item, AC_LUMETRI);
            if (comp) existed++;
            else {
                var q = acQeItem(qseq, sel[i]);
                if (!q) continue;
                var names = acLumetriName ? [acLumetriName] : AC_LUMETRI_NAMES;
                for (var n = 0; n < names.length; n++) {
                    var fx = acLookupEffect("video", names[n]);
                    if (!fx) continue;
                    var before = acSignatures(item);
                    q.addVideoEffect(fx);
                    if (acNewComponent(item, before, AC_LUMETRI)) { acLumetriName = names[n]; added++; break; }
                }
                comp = acFindComponent(item, AC_LUMETRI);
            }
            // propriedade 4 do Lumetri: o caminho do LUT de entrada (texto)
            if (job.lut && comp && comp.properties.numItems > 4 && typeof comp.properties[4].getValue() === "string") {
                comp.properties[4].setValue(job.lut, true);
                marked++;
            }
        }
        if (!clips) return acJson({ ok: false, error: "Selecione no Premiere o clipe (ou os clipes) que vai receber a cor." });
        if (!added && !existed) return acJson({ ok: false, error: "Não achei o efeito Lumetri no Premiere." });
        var project = "";
        if (job.lut && marked) {
            project = String(app.project.path || "");
            if (!project) return acJson({ ok: false, error: "Salve o projeto do Premiere uma vez antes de copiar a cor." });
            app.project.save();
        }
        return acJson({ ok: true, clips: clips, added: added, existed: existed, marked: marked, project: project });
    } catch (err) {
        return acJson({ ok: false, error: String(err) });
    }
}

// fecha o projeto (já salvo) para o Jrector gravar o LUT no .prproj; job.path confere que é o projeto certo
function autocutProjectClose(job) {
    try {
        if (String(app.project.path || "") !== String(job.path || "")) return acJson({ ok: false, error: "O projeto do Premiere mudou." });
        app.project.closeDocument(false, false);
        return acJson({ ok: true });
    } catch (err) {
        return acJson({ ok: false, error: String(err) });
    }
}

// reabre o projeto sem as janelas de aviso (elas travam o script)
function autocutProjectOpen(job) {
    try {
        var ok = app.openDocument(job.path, true, true, true);
        return acJson({ ok: !!ok, error: ok ? "" : "O Premiere não reabriu o projeto." });
    } catch (err) {
        return acJson({ ok: false, error: String(err) });
    }
}

// ---------- SpeedRamp: aplica uma curva entre os keyframes, frame a frame ----------
// job = { lut: [y para u = 0..1] ou null (= desfazer), originals: { id: [[ticks, valor], ...] }, baked: { id: n } }
// id = nodeId do clipe | componente | parâmetro. "originals" guarda os keyframes de antes da curva, para
// reaplicar outra curva (ou desfazer) a partir dos valores originais, não dos frames já gerados.
function acEaseValue(v0, v1, y) {
    if (v0 instanceof Array) {
        var out = [];
        for (var i = 0; i < v0.length; i++) out.push(v0[i] + (v1[i] - v0[i]) * y);
        return out;
    }
    return v0 + (v1 - v0) * y;
}

function acEaseNumeric(v) {
    if (typeof v === "number") return isFinite(v);
    if (v instanceof Array && v.length) {
        for (var i = 0; i < v.length; i++) if (typeof v[i] !== "number") return false;
        return true;
    }
    return false;
}

function acTicksTime(ticks) {
    var t = new Time();
    t.ticks = String(Math.round(ticks));
    return t;
}

function autocutEase(job) {
    try {
        var seq = app.project.activeSequence;
        if (!seq) return acJson({ ok: false, error: "Nenhuma sequência aberta no Premiere." });
        var sel = acSelection();
        if (!sel.length) return acJson({ ok: false, error: "Selecione na timeline o clipe com os keyframes." });
        var frame = Number(seq.timebase);
        var lut = job.lut, n = lut ? lut.length - 1 : 0;
        var originalsOut = {}, bakedOut = {}, params = 0, segments = 0, names = [];
        for (var s = 0; s < sel.length; s++) {
            var item = sel[s].item;
            for (var ci = 0; ci < item.components.numItems; ci++) {
                var comp = item.components[ci];
                for (var pi = 0; pi < comp.properties.numItems; pi++) {
                    var prop = comp.properties[pi];
                    var varying = false;
                    try { varying = prop.isTimeVarying(); } catch (e0) {}
                    if (!varying) continue;
                    var keys = prop.getKeys();
                    if (!keys || keys.length < 2) continue;
                    var id = item.nodeId + "|" + ci + "|" + pi;
                    // keyframes originais: os guardados (se a timeline ainda tem exatamente o que geramos) ou os atuais
                    var orig = [];
                    var stored = job.originals ? job.originals[id] : null;
                    if (stored && job.baked && job.baked[id] === keys.length) {
                        orig = stored;
                    } else {
                        var numeric = true;
                        for (var k = 0; k < keys.length; k++) {
                            var v = prop.getValueAtKey(keys[k]);
                            if (!acEaseNumeric(v)) { numeric = false; break; }
                            orig.push([Number(keys[k].ticks), v]);
                        }
                        if (!numeric) continue;
                    }
                    // tira tudo o que não é keyframe original
                    var keep = {};
                    for (var o = 0; o < orig.length; o++) keep[Math.round(orig[o][0])] = true;
                    for (var r = 0; r < keys.length; r++) {
                        if (!keep[Math.round(Number(keys[r].ticks))]) prop.removeKey(keys[r]);
                    }
                    for (var o2 = 0; o2 < orig.length; o2++) {   // desfazer/reaplicar: valores originais de volta
                        var tk = acTicksTime(orig[o2][0]);
                        prop.addKey(tk);
                        prop.setValueAtKey(tk, orig[o2][1], false);
                    }
                    if (lut) {
                        for (var a = 0; a + 1 < orig.length; a++) {
                            var t0 = orig[a][0], t1 = orig[a + 1][0], v0 = orig[a][1], v1 = orig[a + 1][1];
                            var frames = Math.round((t1 - t0) / frame);
                            for (var f = 1; f < frames; f++) {
                                var u = f / frames, x = u * n, i0 = Math.floor(x), y = lut[i0];
                                if (i0 < n) y += (lut[i0 + 1] - lut[i0]) * (x - i0);
                                var tf = acTicksTime(t0 + f * frame);
                                prop.addKey(tf);
                                prop.setValueAtKey(tf, acEaseValue(v0, v1, y), false);
                                try { prop.setInterpolationTypeAtKey(tf, 0, false); } catch (ie) {}
                            }
                            try { prop.setInterpolationTypeAtKey(acTicksTime(t0), 0, false); } catch (ie2) {}
                            segments++;
                        }
                    }
                    try { prop.setValueAtKey(acTicksTime(orig[0][0]), orig[0][1], true); } catch (ue) {}
                    originalsOut[id] = orig;
                    bakedOut[id] = prop.getKeys().length;
                    params++;
                    names.push(String(comp.displayName) + " › " + String(prop.displayName));
                }
            }
        }
        if (!params) return acJson({ ok: false, error: "O clipe selecionado não tem dois ou mais keyframes em nenhuma propriedade." });
        return acJson({ ok: true, params: params, segments: segments, names: names,
                        originals: originalsOut, baked: bakedOut });
    } catch (err) {
        return acJson({ ok: false, error: String(err) });
    }
}

// ---------- Galeria (biblioteca local de presets) ----------
// Os presets vivem em arquivos no computador (pasta da Galeria do Jrector), não no projeto:
//   sequência  -> .prproj gerado por "Salvar sequência" (zoom, transição, camada de ajuste, SFX montado…)
//   mogrt      -> .mogrt
//   mídia      -> áudio (SFX), vídeo ou imagem
// Ao inserir, o arquivo é importado numa pasta "Jrector Galeria" do projeto (uma vez só) e entra no cursor.
var AC_LIB_BIN = "Jrector Galeria";

function acLibBin() {
    return acFindBin(app.project.rootItem, AC_LIB_BIN);
}

// pasta da categoria dentro de "Jrector Galeria" (mesma estrutura da pasta no computador)
function acLibCategoryBin(category) {
    var root = acLibBin();
    return category ? acFindBin(root, category) : root;
}

function acSamePath(a, b) {
    return String(a).replace(/\//g, "\\").toLowerCase() === String(b).replace(/\//g, "\\").toLowerCase();
}

function acFindMedia(bin, path) {
    for (var i = 0; i < bin.children.numItems; i++) {
        var ch = bin.children[i];
        if (ch.type === ProjectItemType.BIN) {
            var found = acFindMedia(ch, path);
            if (found) return found;
        } else {
            try { if (acSamePath(ch.getMediaPath(), path)) return ch; } catch (e) {}
        }
    }
    return null;
}

// mídia da Galeria no projeto: reaproveita se já foi importada, senão importa na pasta da categoria
function acEnsureMedia(category, path) {
    var item = acFindMedia(acLibBin(), path);
    if (item) return item;
    var bin = acLibCategoryBin(category);
    app.project.importFiles([path], true, bin, false);
    return acFindMedia(bin, path);
}

// sequência salva: uma pasta por preset (com a sequência e a mídia dela) dentro da categoria
function acEnsureSequence(category, key, path, ids) {
    var bin = acLibCategoryBin(category);
    var holder = acChildByName(bin, key);
    if (!holder) holder = bin.createBin(key);
    if (!holder.children.numItems) {
        var before = {};
        for (var b0 = 0; b0 < app.project.sequences.numSequences; b0++) before[app.project.sequences[b0].sequenceID] = true;
        app.project.importSequences(path, ids || []);
        for (var b1 = 0; b1 < app.project.sequences.numSequences; b1++) {
            var ns = app.project.sequences[b1];
            if (!before[ns.sequenceID] && ns.projectItem) ns.projectItem.moveBin(holder);
        }
    }
    return holder;
}

// espelha a pasta da Galeria no projeto: job.items = [{kind, path, category, key, sequenceIds}]
function autocutLibSync(job) {
    try {
        if (!app.project) return acJson({ ok: false, error: "Nenhum projeto aberto." });
        var added = 0, skipped = 0;
        for (var i = 0; i < job.items.length; i++) {
            var it = job.items[i];
            if (!new File(it.path).exists) { skipped++; continue; }
            if (it.kind === "media") {
                if (acFindMedia(acLibBin(), it.path)) continue;
                if (acEnsureMedia(it.category, it.path)) added++;
            } else if (it.kind === "sequence") {
                var bin = acLibCategoryBin(it.category);
                var h = acChildByName(bin, it.key);
                if (h && h.children.numItems) continue;
                acEnsureSequence(it.category, it.key, it.path, it.sequenceIds);
                added++;
            } else {
                acLibCategoryBin(it.category);   // MOGRT não entra no painel de projeto: só a pasta da categoria
                skipped++;
            }
        }
        return acJson({ ok: true, added: added, skipped: skipped });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

function acChildByName(bin, name) {
    for (var i = 0; i < bin.children.numItems; i++) if (bin.children[i].name === name) return bin.children[i];
    return null;
}

// trilhas livres: a primeira faixa de 'count' trilhas seguidas sem nada entre start e end (cria trilhas se faltar)
function acFreeTracks(seq, video, start, end, count) {
    var tracks = video ? seq.videoTracks : seq.audioTracks;
    function busy(t) {
        if (t >= tracks.numTracks) return false;
        var tr = tracks[t];
        try { if (tr.isLocked()) return true; } catch (e) {}
        for (var c = 0; c < tr.clips.numItems; c++) {
            var cl = tr.clips[c];
            if (Number(cl.start.ticks) < end && Number(cl.end.ticks) > start) return true;
        }
        return false;
    }
    var base = 0;
    while (true) {
        var ok = true;
        for (var k = 0; k < count; k++) if (busy(base + k)) { ok = false; break; }
        if (ok) break;
        base++;
    }
    var missing = base + count - tracks.numTracks;
    if (missing > 0) {
        app.enableQE();
        var q = qe.project.getActiveSequence();
        if (video) q.addTracks(missing, tracks.numTracks, 0);
        else q.addTracks(0, 0, missing, 1, tracks.numTracks);
    }
    return base;
}

function acClipAt(track, ticks) {
    for (var c = 0; c < track.clips.numItems; c++) {
        if (Math.abs(Number(track.clips[c].start.ticks) - ticks) < 2) return track.clips[c];
    }
    return null;
}

// copia efeitos, valores e keyframes de um clipe para outro (mesma mídia e mesmo ponto de entrada)
function acCopyComponents(src, dst, video, trackIndex, timeF, headTicks) {
    // timeF: tempo do preset; headTicks: quanto foi cortado do começo do clipe (início escolhido na Galeria)
    timeF = timeF || 1; headTicks = headTicks || 0;
    var stretch = Math.abs(timeF - 1) > 0.001 || headTicks, inT = Number(src.inPoint.ticks);
    var copied = 0, missing = [];
    app.enableQE();
    var qseq = qe.project.getActiveSequence();
    for (var ci = 0; ci < src.components.numItems; ci++) {
        var sc = src.components[ci];
        var dc = null;
        // as intrínsecas (Movimento, Opacidade, Volume…) já existem no clipe novo, na mesma ordem
        if (ci < dst.components.numItems && dst.components[ci].matchName === sc.matchName) dc = dst.components[ci];
        if (!dc) {
            var fx = acLookupEffect(video ? "video" : "audio", sc.displayName);
            var q = acQeItem(qseq, { kind: video ? "Video" : "Audio", track: trackIndex, item: dst });
            if (!fx || !q) { missing.push(String(sc.displayName)); continue; }
            if (video) q.addVideoEffect(fx); else q.addAudioEffect(fx);
            dc = dst.components[dst.components.numItems - 1];
            if (!dc || dc.matchName !== sc.matchName) { missing.push(String(sc.displayName)); continue; }
        }
        for (var pi = 0; pi < sc.properties.numItems && pi < dc.properties.numItems; pi++) {
            var sp = sc.properties[pi], dp = dc.properties[pi];
            try {
                if (sp.isTimeVarying()) {
                    dp.setTimeVarying(true);
                    var keys = sp.getKeys() || [];
                    for (var k = 0; k < keys.length; k++) {
                        var kt = keys[k];
                        if (stretch) {   // tempo do preset: a animação acontece mais rápida/devagar
                            kt = new Time();
                            kt.ticks = String(Math.round(inT + (Number(keys[k].ticks) - inT - headTicks) * timeF));
                        }
                        dp.addKey(kt);
                        dp.setValueAtKey(kt, sp.getValueAtKey(keys[k]), false);
                    }
                } else {
                    dp.setValue(sp.getValue(), false);
                }
            } catch (pe) {}
        }
        copied++;
    }
    return { copied: copied, missing: missing };
}

// volume do clipe de áudio em dB (no Premiere o "Nível" guarda 10^((dB-15)/20): 0 dB = 0,1778)
function acSetGain(clip, db) {
    if (!clip || !db) return false;
    for (var c = 0; c < clip.components.numItems; c++) {
        var comp = clip.components[c];
        if (String(comp.displayName) !== "Volume" && String(comp.matchName).indexOf("Volume") < 0) continue;
        for (var p = 0; p < comp.properties.numItems; p++) {
            var prop = comp.properties[p], n = String(prop.displayName);
            if (n === "Level" || n === "Nível" || (p === 1 && comp.properties.numItems > 1)) {
                prop.setValue(Math.pow(10, (db - 15) / 20), true);
                return true;
            }
        }
    }
    return false;
}

// os clipes de áudio que entraram com o item (o próprio, ou o áudio do vídeo) naquele ponto
function acAudioAt(seq, item, ticks) {
    var out = [];
    for (var t = 0; t < seq.audioTracks.numTracks; t++) {
        var c = acClipAt(seq.audioTracks[t], ticks);
        if (c && c.projectItem && c.projectItem.nodeId === item.nodeId) out.push(c);
    }
    return out;
}

// escala e posição extras ao inserir: multiplica a Escala e desloca a Posição do Movimento do clipe
// (dx/dy em fração do quadro, que é como o Premiere guarda a Posição); camadas de ajuste ficam como estão
function acScaleClip(clip, factor, dx, dy) {
    dx = dx || 0; dy = dy || 0;
    var scaled = factor && Math.abs(factor - 1) >= 0.001;
    if (!clip || (!scaled && !dx && !dy)) return;
    try { if (clip.isAdjustmentLayer && clip.isAdjustmentLayer()) return; } catch (e0) {}
    for (var c = 0; c < clip.components.numItems; c++) {
        var comp = clip.components[c];
        if (comp.matchName !== "AE.ADBE Motion") continue;
        var prop = comp.properties[1];   // Escala
        if (scaled) {
            try {
                if (prop.isTimeVarying()) {
                    var keys = prop.getKeys() || [];
                    for (var k = 0; k < keys.length; k++) prop.setValueAtKey(keys[k], prop.getValueAtKey(keys[k]) * factor, false);
                } else {
                    prop.setValue(prop.getValue() * factor, true);
                }
            } catch (e) {}
        }
        if (dx || dy) {
            var pos = comp.properties[0];   // Posição
            try {
                if (pos.isTimeVarying()) {
                    var pk = pos.getKeys() || [];
                    for (var k2 = 0; k2 < pk.length; k2++) {
                        var v = pos.getValueAtKey(pk[k2]);
                        pos.setValueAtKey(pk[k2], [v[0] + dx, v[1] + dy], false);
                    }
                } else {
                    var v0 = pos.getValue();
                    pos.setValue([v0[0] + dx, v0[1] + dy], true);
                }
            } catch (e2) {}
        }
        return;
    }
}

// força do zoom: Escala dos efeitos (Movimento, Transformar…) de uma camada de ajuste vira 100 + (valor - 100) × k
function acZoomStrength(clip, k) {
    if (!clip || !k || Math.abs(k - 1) < 0.001) return;
    function strong(v) { return typeof v === "number" ? 100 + (v - 100) * k : v; }
    for (var c = 0; c < clip.components.numItems; c++) {
        var comp = clip.components[c];
        for (var p = 0; p < comp.properties.numItems; p++) {
            var prop = comp.properties[p];
            // "Escala" (Movimento) e "Dimensionar altura/largura" (Transformar); o "uniformemente" é sim/não e fica
            if (!/escala|scale|dimensionar/i.test(String(prop.displayName))) continue;
            try {
                if (prop.isTimeVarying()) {
                    var keys = prop.getKeys() || [];
                    for (var i = 0; i < keys.length; i++) prop.setValueAtKey(keys[i], strong(prop.getValueAtKey(keys[i])), false);
                } else if (typeof prop.getValue() === "number") {
                    prop.setValue(strong(prop.getValue()), true);
                }
            } catch (e) {}
        }
    }
}

function acIsAdjustment(clip) {
    try { if (clip.isAdjustmentLayer && clip.isAdjustmentLayer()) return true; } catch (e) {}
    try { if (clip.projectItem && clip.projectItem.isAdjustmentLayer && clip.projectItem.isAdjustmentLayer()) return true; } catch (e2) {}
    return false;
}

function acPlaceItem(seq, track, item, startTicks, inTicks, outTicks) {
    try {
        // o Premiere arredonda para baixo na grade de quadros: meio quadro a mais = quadro mais próximo
        item.setInPoint(inTicks / 254016000000 + 0.02, 4);
        item.setOutPoint(outTicks / 254016000000 + 0.02, 4);
    } catch (e) {}
    track.overwriteClip(item, acTicksTime(startTicks).seconds);
    try { item.clearInPoint(); item.clearOutPoint(); } catch (e2) {}
}

function autocutLibSave(job) {
    try {
        var seq = app.project.activeSequence;
        if (job.sequenceId) {   // uma sequência específica (sem precisar abrir)
            seq = null;
            for (var q = 0; q < app.project.sequences.numSequences; q++)
                if (String(app.project.sequences[q].sequenceID) === String(job.sequenceId)) seq = app.project.sequences[q];
        }
        if (!seq) return acJson({ ok: false, error: "Abra no Premiere a sequência que vai virar preset." });
        var n = 0;
        for (var t = 0; t < seq.videoTracks.numTracks; t++) n += seq.videoTracks[t].clips.numItems;
        for (var a = 0; a < seq.audioTracks.numTracks; a++) n += seq.audioTracks[a].clips.numItems;
        if (!n) return acJson({ ok: false, error: "A sequência ativa está vazia." });
        var ok = seq.exportAsProject(job.path);
        return acJson({ ok: !!ok || ok === undefined, sequence: seq.name, clips: n });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

function autocutLibInsert(job) {
    try {
        var seq = app.project.activeSequence;
        if (!seq) return acJson({ ok: false, error: "Nenhuma sequência aberta no Premiere." });
        if (!job.projectSeqId && !new File(job.path).exists)   // sem isso o Premiere abre um aviso que trava os scripts
            return acJson({ ok: false, error: "O arquivo do preset não existe mais: " + job.path });
        var at = Number(seq.getPlayerPosition().ticks);
        // onde inserir: no cursor, no início do clipe selecionado ou no lugar dos selecionados
        var sel = [];
        if (job.where === "selected" || job.where === "replace") {
            sel = acSelection();
            if (!sel.length) return acJson({ ok: false, error: "Selecione um clipe na timeline (ou escolha “No cursor”)." });
            at = Number(sel[0].item.start.ticks);
            for (var s0 = 1; s0 < sel.length; s0++) at = Math.min(at, Number(sel[s0].item.start.ticks));
        }
        function removeSelected(onlyAudio) {
            for (var r0 = 0; r0 < sel.length; r0++) {
                if (onlyAudio !== undefined && (sel[r0].kind === "Audio") !== onlyAudio) continue;
                try { sel[r0].item.remove(false, false); } catch (re) {}
            }
        }
        var startTicks = Math.round((job.start || 0) * 254016000000);

        // marcador (no preset de sequência o tempo estica a distância até ele também)
        if (job.kind !== "media")
            at = Math.max(0, at - Math.round((job.anchor || 0) * 254016000000 * (job.kind === "sequence" && job.time ? job.time : 1)));

        if (job.kind === "mogrt") {
            if (job.where === "replace") removeSelected();
            var vt = acFreeTracks(seq, true, at, at + 1, 1);
            var mg = seq.importMGT(job.path, String(at), vt, 0);
            if (mg && (job.start || job.end)) {   // trecho escolhido na prévia: corta o começo/fim do gráfico
                try {
                    // in/out escolhem o pedaço do gráfico; o tamanho na timeline só muda pelo "end"
                    var tps = 254016000000, inT = Math.round((job.start || 0) * tps);
                    var outT = job.end && job.end > (job.start || 0) ? Math.round(job.end * tps) : Number(mg.outPoint.ticks);
                    var mi = new Time(); mi.ticks = String(inT); mg.inPoint = mi;
                    var mo = new Time(); mo.ticks = String(outT); mg.outPoint = mo;
                    var me = new Time(); me.ticks = String(Number(mg.start.ticks) + (outT - inT)); mg.end = me;
                } catch (te) {}
            }
            if (mg) acScaleClip(mg, job.scale || 1, job.dx, job.dy);
            return acJson({ ok: !!mg, kind: "mogrt", name: job.name, track: vt + 1 });
        }

        if (job.kind === "media") {
            var item = acEnsureMedia(job.category, job.path);
            if (!item) return acJson({ ok: false, error: "O Premiere não importou " + job.name });
            var full = 254016000000 * 5;
            try { full = Number(item.getOutPoint().ticks); } catch (de) {}
            var outT = job.end > 0 ? Math.min(full, Math.round(job.end * 254016000000)) : full;   // fim escolhido
            var inT = Math.min(startTicks, Math.max(0, outT - 254016000000 / 30));               // início escolhido
            var dur = outT - inT;
            // marcador de sincronia: é ele que cai no ponto escolhido (o clipe começa um pouco antes)
            var anchorT = Math.round((job.anchor || 0) * 254016000000);
            at = Math.max(0, at - anchorT);
            function gainAt(t) {
                var a = acAudioAt(seq, item, t);
                for (var g = 0; g < a.length; g++) acSetGain(a[g], job.gain || 0);
                if (!audioOnly) {   // a escala vale para o vídeo/imagem que entrou
                    for (var vt2 = 0; vt2 < seq.videoTracks.numTracks; vt2++) {
                        var vc = acClipAt(seq.videoTracks[vt2], t);
                        if (vc && vc.projectItem && vc.projectItem.nodeId === item.nodeId) acScaleClip(vc, job.scale || 1, job.dx, job.dy);
                    }
                }
            }
            var audioOnly = job.audio === true;
            var tracks = audioOnly ? seq.audioTracks : seq.videoTracks;
            if (job.where === "replace") {
                // cada clipe selecionado do mesmo tipo (áudio para SFX, vídeo para mídia) vira este arquivo
                var spots = [];
                for (var r1 = 0; r1 < sel.length; r1++)
                    if ((sel[r1].kind === "Audio") === audioOnly)
                        spots.push({ t: Math.max(0, Number(sel[r1].item.start.ticks) - anchorT), tr: sel[r1].track });
                if (spots.length) {
                    removeSelected(audioOnly);
                    for (var r2 = 0; r2 < spots.length; r2++) {
                        acPlaceItem(seq, tracks[spots[r2].tr], item, spots[r2].t, inT, outT);
                        gainAt(spots[r2].t);
                    }
                    return acJson({ ok: true, kind: "media", name: job.name, replaced: spots.length, track: spots[0].tr + 1 });
                }
                removeSelected();
            }
            var ti = acFreeTracks(seq, !audioOnly, at, at + dur, 1);
            acPlaceItem(seq, tracks[ti], item, at, inT, outT);
            gainAt(at);
            return acJson({ ok: true, kind: "media", name: job.name, track: ti + 1 });
        }

        // sequência salva: importa o .prproj uma vez (pasta do preset dentro da categoria) e copia o conteúdo
        if (job.where === "replace") removeSelected();
        var src = acLibSourceSeq(job);
        if (!src) return acJson({ ok: false, error: "Não achei a sequência dentro do preset " + job.name });
        if (src.sequenceID === seq.sequenceID) return acJson({ ok: false, error: "Abra outra sequência para inserir o preset." });

        var length = 0, usedV = 0, usedA = 0;
        for (var v = 0; v < src.videoTracks.numTracks; v++) {
            for (var c1 = 0; c1 < src.videoTracks[v].clips.numItems; c1++) {
                length = Math.max(length, Number(src.videoTracks[v].clips[c1].end.ticks));
                usedV = Math.max(usedV, v + 1);
            }
        }
        for (var au = 0; au < src.audioTracks.numTracks; au++) {
            for (var c2 = 0; c2 < src.audioTracks[au].clips.numItems; c2++) {
                length = Math.max(length, Number(src.audioTracks[au].clips[c2].end.ticks));
                usedA = Math.max(usedA, au + 1);
            }
        }
        var timeF = job.time && job.time > 0 ? job.time : 1;   // tempo do preset (1 = como foi salvo)
        // trecho escolhido na Galeria (início/fim, no tempo do preset salvo)
        var S = Math.max(0, Math.round((job.start || 0) * 254016000000));
        var E = job.end && job.end > (job.start || 0) ? Math.min(length, Math.round(job.end * 254016000000)) : length;
        length = Math.round((E - S) * Math.max(1, timeF));
        var baseV = usedV ? acFreeTracks(seq, true, at, at + length, usedV) : 0;
        var baseA = usedA ? acFreeTracks(seq, false, at, at + length, usedA) : 0;
        var placed = 0, skipped = [], missingFx = [];
        var placedAudio = {};   // áudio que entrou junto com um vídeo (clipe com som): não entra de novo
        for (var v2 = 0; v2 < usedV; v2++) {
            var st = src.videoTracks[v2], tt = seq.videoTracks[baseV + v2];
            for (var c3 = 0; c3 < st.clips.numItems; c3++) {
                var cl = st.clips[c3];
                if (!cl.projectItem) { skipped.push(String(cl.name)); continue; }
                var cs = Number(cl.start.ticks), ce = Number(cl.end.ticks);
                if (ce <= S || cs >= E) continue;   // fora do trecho escolhido
                var head = Math.max(0, S - cs), tail = Math.max(0, ce - E);
                var start = at + Math.round((cs + head - S) * timeF);
                var path0 = "";
                try { path0 = cl.projectItem.getMediaPath(); } catch (pe0) {}
                var synthetic = acIsAdjustment(cl) || !path0;   // camada de ajuste/cor: o tamanho estica junto
                if (synthetic) acPlaceItem(seq, tt, cl.projectItem, start, Number(cl.inPoint.ticks), Number(cl.outPoint.ticks));
                else acPlaceItem(seq, tt, cl.projectItem, start, Number(cl.inPoint.ticks) + head, Number(cl.outPoint.ticks) - tail);
                var nc = acClipAt(tt, start);
                if (!nc) { skipped.push(String(cl.name)); continue; }
                if (synthetic && (Math.abs(timeF - 1) > 0.001 || head || tail)) {
                    try {
                        var ne = new Time();
                        ne.ticks = String(Number(nc.start.ticks) + Math.round((ce - tail - cs - head) * timeF));
                        nc.end = ne;
                    } catch (te) {}
                }
                var r = acCopyComponents(cl, nc, true, baseV + v2, synthetic ? timeF : 1, synthetic ? head : 0);
                if (acIsAdjustment(nc)) acZoomStrength(nc, job.scale || 1);   // na camada de ajuste: força do zoom
                acScaleClip(nc, job.scale || 1, job.dx, job.dy);
                missingFx = missingFx.concat(r.missing);
                placed++;
                placedAudio[cl.projectItem.nodeId + "@" + cl.start.ticks] = true;
            }
        }
        for (var a2 = 0; a2 < usedA; a2++) {
            var sa = src.audioTracks[a2], ta = seq.audioTracks[baseA + a2];
            for (var c4 = 0; c4 < sa.clips.numItems; c4++) {
                var ac = sa.clips[c4];
                if (!ac.projectItem) { skipped.push(String(ac.name)); continue; }
                if (placedAudio[ac.projectItem.nodeId + "@" + ac.start.ticks]) continue;
                var as0 = Number(ac.start.ticks), ae0 = Number(ac.end.ticks);
                if (ae0 <= S || as0 >= E) continue;
                var ahead = Math.max(0, S - as0), atail = Math.max(0, ae0 - E);
                var astart = at + Math.round((as0 + ahead - S) * timeF);   // o som cai no tempo novo
                acPlaceItem(seq, ta, ac.projectItem, astart, Number(ac.inPoint.ticks) + ahead, Number(ac.outPoint.ticks) - atail);
                var na = acClipAt(ta, astart);
                if (!na) { skipped.push(String(ac.name)); continue; }
                var ra = acCopyComponents(ac, na, false, baseA + a2);
                missingFx = missingFx.concat(ra.missing);
                placed++;
            }
        }
        return acJson({ ok: placed > 0, kind: "sequence", name: job.name, placed: placed, skipped: skipped,
                        missing: missingFx, videoTrack: baseV + 1, audioTrack: baseA + 1,
                        error: placed ? "" : "Nada para inserir (itens sem mídia, como textos, não entram)." });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// ---------- Galeria: prévia renderizada de uma sequência salva ----------
function acLibSourceSeq(job) {
    if (job.projectSeqId) {   // sequência que já está no projeto (na pasta Jrector Galeria do painel)
        for (var q = 0; q < app.project.sequences.numSequences; q++)
            if (app.project.sequences[q].sequenceID === job.projectSeqId) return app.project.sequences[q];
        return null;
    }
    var holder = acEnsureSequence(job.category, job.key, job.path, job.sequenceIds);
    var src = null;
    function findSeq(folder) {
        for (var c = 0; c < folder.children.numItems && !src; c++) {
            var ch = folder.children[c];
            if (ch.type === ProjectItemType.BIN) findSeq(ch);
            else {
                for (var s = 0; s < app.project.sequences.numSequences; s++) {
                    var sq = app.project.sequences[s];
                    if (sq.projectItem && sq.projectItem.nodeId === ch.nodeId) { src = sq; break; }
                }
            }
        }
    }
    findSeq(holder);
    return src;
}

function acSeqLength(seq) {
    var length = 0;
    for (var v = 0; v < seq.videoTracks.numTracks; v++)
        for (var c = 0; c < seq.videoTracks[v].clips.numItems; c++) length = Math.max(length, Number(seq.videoTracks[v].clips[c].end.ticks));
    for (var a = 0; a < seq.audioTracks.numTracks; a++)
        for (var c2 = 0; c2 < seq.audioTracks[a].clips.numItems; c2++) length = Math.max(length, Number(seq.audioTracks[a].clips[c2].end.ticks));
    return length / 254016000000;
}

// tamanho e duração da sequência do preset (para gerar a amostra do mesmo tamanho)
function autocutLibInfo(job) {
    try {
        if (!job.projectSeqId && !new File(job.path).exists) return acJson({ ok: false, error: "O arquivo do preset não existe mais." });
        if (job.kind === "mogrt") {   // o MOGRT se adapta à sequência: usa o tamanho da sequência aberta
            var a = app.project.activeSequence;
            if (!a) return acJson({ ok: false, error: "Abra uma sequência no Premiere (a prévia usa o tamanho dela)." });
            return acJson({ ok: true, width: a.frameSizeHorizontal, height: a.frameSizeVertical,
                            fps: 254016000000 / Number(a.timebase), length: job.length || 5 });
        }
        var src = acLibSourceSeq(job);
        if (!src) return acJson({ ok: false, error: "Não achei a sequência dentro do preset." });
        return acJson({ ok: true, width: src.frameSizeHorizontal, height: src.frameSizeVertical,
                        fps: 254016000000 / Number(src.timebase), length: acSeqLength(src) });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// monta uma sequência temporária com a amostra embaixo e o preset por cima, exporta e apaga a temporária
function autocutLibPreview(job) {
    var prev = app.project.activeSequence, temp = null;
    try {
        var src = job.kind === "mogrt" ? prev : acLibSourceSeq(job);
        if (!src) return acJson({ ok: false, error: job.kind === "mogrt" ? "Abra uma sequência no Premiere."
                                                                         : "Não achei a sequência dentro do preset." });
        var sample = acEnsureMedia("(prévias)", job.sample);
        if (!sample) return acJson({ ok: false, error: "Não consegui importar o vídeo de amostra." });
        temp = app.project.createNewSequenceFromClips("Jrector prévia", [sample], acLibCategoryBin("(prévias)"));
        if (!temp) return acJson({ ok: false, error: "O Premiere não criou a sequência da prévia." });
        try { temp.setSettings(src.getSettings()); } catch (se) {}
        app.project.openSequence(temp.sequenceID);
        temp.setPlayerPosition("0");
        autocutLibInsert({ kind: job.kind === "mogrt" ? "mogrt" : "sequence", path: job.path, name: job.name, key: job.key,
                           category: job.category, sequenceIds: job.sequenceIds, where: "cursor", projectSeqId: job.projectSeqId,
                           // no quadro do projeto: com a escala e a posição escolhidas (é o resultado final)
                           scale: job.onFrame ? (job.scale || 1) : 1, dx: job.onFrame ? job.dx : 0, dy: job.onFrame ? job.dy : 0,
                           start: job.kind === "mogrt" ? job.start : 0, end: job.kind === "mogrt" ? job.end : 0 });
        var length = job.kind === "mogrt" ? 0 : acSeqLength(src);
        if (job.kind === "mogrt") {   // até onde vai o gráfico (fora a amostra na V1)
            for (var v = 1; v < temp.videoTracks.numTracks; v++)
                for (var c = 0; c < temp.videoTracks[v].clips.numItems; c++)
                    length = Math.max(length, temp.videoTracks[v].clips[c].end.seconds);
            length = Math.min(length || 5, job.maxLen || 20);
        }
        temp.setInPoint(0);
        temp.setOutPoint(Math.max(0.5, length));
        var ok = temp.exportAsMediaDirect(job.out, job.epr, 1);
        return acJson({ ok: new File(job.out).exists, rendered: ok, length: length,
                        error: new File(job.out).exists ? "" : "O Premiere não exportou a prévia." });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    } finally {
        try { if (temp) app.project.deleteSequence(temp); } catch (de) {}
        try {   // a amostra só serviu para renderizar: sai do projeto
            var pb = acChildByName(acLibBin(), "(prévias)");
            if (pb) pb.deleteBin();
        } catch (be) {}
        try { if (prev) app.project.openSequence(prev.sequenceID); } catch (oe) {}
    }
}

// ---------- Galeria: quadro atual da sequência ativa (fundo da prévia) ----------
function autocutLibFrame(job) {
    try {
        var seq = app.project.activeSequence;
        if (!seq) return acJson({ ok: false, error: "Nenhuma sequência aberta no Premiere." });
        app.enableQE();
        var q = qe.project.getActiveSequence();
        var tc = q.CTI.timecode;
        q.exportFramePNG(tc, job.out);   // o Premiere grava em segundo plano (às vezes pondo .png no fim)
        return acJson({ ok: true, width: seq.frameSizeHorizontal, height: seq.frameSizeVertical, timecode: tc });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}

// ---------- Galeria: o que está na pasta "Jrector Galeria" do painel de projeto ----------
// bins: na ordem do painel; cada item: sequência (id) ou mídia (caminho); holder = pasta do preset importado do disco
function autocutLibTree(job) {
    try {
        if (!app.project) return acJson({ ok: true, bins: [] });
        var root = acChildByName(app.project.rootItem, AC_LIB_BIN);   // só lê: não cria a pasta
        if (!root) return acJson({ ok: true, bins: [] });
        var seqById = {};
        for (var s = 0; s < app.project.sequences.numSequences; s++) {
            var sq = app.project.sequences[s];
            if (sq.projectItem) seqById[sq.projectItem.nodeId] = sq;
        }
        var bins = [];
        function walk(bin, out, holder) {
            for (var c = 0; c < bin.children.numItems; c++) {
                var ch = bin.children[c];
                if (ch.type === ProjectItemType.BIN) { walk(ch, out, ch.name); continue; }
                var seq = seqById[ch.nodeId];
                if (seq) { out.push({ kind: "sequence", name: ch.name, id: seq.sequenceID, holder: holder || "" }); continue; }
                var path = "";
                try { path = ch.getMediaPath(); } catch (e) {}
                if (path) out.push({ kind: "media", name: ch.name, path: path, holder: holder || "" });
            }
        }
        for (var i = 0; i < root.children.numItems; i++) {
            var b = root.children[i];
            if (b.type !== ProjectItemType.BIN) continue;
            var items = [];
            walk(b, items, "");
            bins.push({ name: b.name, items: items });
        }
        return acJson({ ok: true, bins: bins });
    } catch (e) {
        return acJson({ ok: false, error: String(e) });
    }
}
