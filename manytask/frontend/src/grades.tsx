import {type FormEvent, useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, TextArea, TextInput, ThemeProvider} from '@gravity-ui/uikit';
import '@gravity-ui/uikit/styles/styles.css';
import './grades.css';

type Row = {
  username: string;
  first_name?: string;
  last_name?: string;
  scores: Record<string, number>;
  solved: Record<string, boolean>;
  grade: number;
  grade_is_override: boolean;
  total_score: number;
  comment?: string | null;
};

type Task = {name: string; group: string};
type Snapshot = {students: Row[]; tasks: Task[]};
type Editor = {row: Row; action: 'score'; task: string} | {row: Row; action: 'comment' | 'grade'};
type Settings = {
  dataUrl: string;
  writes: Record<Editor['action'] | 'clear_grade', string>;
  csrf: string;
  canEdit: boolean;
  filename: string;
};
type Column = {field: string; label: string; task?: Task};

declare global {
  function searchTermVariants(term: string): string[];
  function matchesSearchVariants(value: string, variants: string[]): boolean;
  function buildGradebookCsv(
    table: {getColumns(): {isVisible(): boolean; getField(): string}[]; getData(): Row[]},
    groups: Record<string, Task[]>,
  ): string;
}

const PAGE_SIZE = 25;
const readTheme = () => document.documentElement.dataset.bsTheme === 'dark' ? 'dark' : 'light';

// The API stores HTML-escaped comments for the Tabulator formatter. React and CSV need plain text.
const COMMENT_ENTITIES: Record<string, string> = {'&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#x27;': "'"};

function plainComment(comment: string | null | undefined) {
  return comment?.replace(/&(?:amp|lt|gt|quot|#x27);/g, entity => COMMENT_ENTITIES[entity]) ?? '';
}

function groupTotal(row: Row, tasks: Task[]) {
  return tasks.reduce((sum, task) => sum + (row.scores[task.name] ?? 0), 0);
}

async function requestJson(url: string, init?: RequestInit) {
  const response = await fetch(url, init);
  if (!response.ok) {
    const error = await response.json().catch(() => undefined);
    throw new Error(error?.message || `Request returned HTTP ${response.status}.`);
  }
  return response.json();
}

function Gradebook({settings}: {settings: Settings}) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [theme, setTheme] = useState(readTheme);
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [collapsed, setCollapsed] = useState<string[]>([]);
  const [editor, setEditor] = useState<Editor>();
  const [value, setValue] = useState('');
  const [solved, setSolved] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const lifetime = new AbortController();
    requestJson(settings.dataUrl, {signal: lifetime.signal})
      .then(setSnapshot)
      .catch(error => {if (!lifetime.signal.aborted) setError(String(error.message));});
    const observer = new MutationObserver(() => setTheme(readTheme()));
    observer.observe(document.documentElement, {attributes: true, attributeFilter: ['data-bs-theme']});
    return () => {lifetime.abort(); observer.disconnect();};
  }, [settings.dataUrl]);

  useEffect(() => {
    if (editor) dialog.current?.showModal();
  }, [editor]);

  function openEditor(next: Editor) {
    const {row, action} = next;
    if (pending) return;
    setError('');
    setNotice('');
    setEditor(next);
    const initial = action === 'score' ? row.scores[next.task] : action === 'comment' ? plainComment(row.comment) : row.grade;
    setValue(String(initial ?? ''));
    setSolved(action === 'score' && Boolean(row.solved[next.task]));
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editor || pending) return;

    const {row, action} = editor;
    const clear = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'clear';
    const body = action === 'score'
      ? {row_data: row, new_scores: {[editor.task]: Number(value)}, new_solved: {[editor.task]: solved}}
      : {username: row.username, [action]: action === 'grade' ? Number(value) : value};
    setError('');
    setPending(true);
    try {
      const result = await requestJson(settings.writes[clear ? 'clear_grade' : action], {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': settings.csrf},
        body: JSON.stringify(body),
      });
      if (!result.success) throw new Error(result.message || 'The update failed.');
      setNotice('Saved.');
      try {
        setSnapshot(await requestJson(settings.dataUrl));
      } catch {
        setNotice('Saved. Reload the page to display the latest values.');
      }
      dialog.current?.close();
    } catch (error) {
      setError(error instanceof Error ? error.message : 'The update failed.');
    } finally {
      setPending(false);
    }
  }

  if (!snapshot) return error ? <p role="alert">{error}</p> : <p role="status">Loading gradebook…</p>;

  const groups = snapshot.tasks.reduce<Record<string, Task[]>>((result, task) => {
    (result[task.group] ??= []).push(task);
    return result;
  }, Object.create(null));
  const columns: Column[] = [
    {field: 'username', label: 'Username'},
    {field: 'total_score', label: 'Total score'},
    {field: 'grade', label: 'Grade'},
    ...(settings.canEdit ? [{field: 'comment', label: 'Comment'}] : []),
    ...Object.entries(groups).flatMap(([group, tasks]) => collapsed.includes(group)
      ? [{field: `${group}_collapsed`, label: group}]
      : tasks.map(task => ({field: `scores.${task.name}`, label: task.name, task}))),
  ];
  const terms = searchTermVariants(query);
  const filtered = snapshot.students.filter(row => matchesSearchVariants(
    [row.username, row.first_name, row.last_name].filter(Boolean).join(' '), terms,
  ));
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const shown = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

  function downloadCsv() {
    if (!snapshot) return;
    const csv = buildGradebookCsv({
      getColumns: () => columns.map(column => ({isVisible: () => true, getField: () => column.field})),
      getData: () => snapshot.students.map(row => ({...row, comment: plainComment(row.comment)})),
    }, groups);
    const url = URL.createObjectURL(new Blob([csv], {type: 'text/csv;charset=utf-8'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = settings.filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <ThemeProvider theme={theme} scoped>
    <div className="gravity-gradebook">
      <div className="grades-controls">
        <label htmlFor="gradebook-search">Search students
          <TextInput id="gradebook-search" value={query} onUpdate={next => {setQuery(next); setPage(0);}} />
        </label>
        <Button onClick={downloadCsv}>Download CSV</Button>
        {Object.keys(groups).map(group => <Button key={group} aria-pressed={collapsed.includes(group)} onClick={() => {
          setCollapsed(current => current.includes(group) ? current.filter(name => name !== group) : [...current, group]);
        }}>{collapsed.includes(group) ? 'Expand' : 'Collapse'} {group}</Button>)}
      </div>
      <p role="status">{filtered.length} students. Page {page + 1} of {pageCount}. {notice}</p>
      <div className="gradebook-scroll" role="region" aria-label="Gradebook" tabIndex={0}>
        <table>
          <thead><tr>{columns.map(column => <th scope="col" key={column.field}>{column.label}</th>)}</tr></thead>
          <tbody>{shown.map(row => <tr key={row.username}>
            <th scope="row">{row.username}</th><td>{row.total_score}</td><td>{settings.canEdit ? <Button
              aria-label={`Edit grade for ${row.username}`} onClick={() => openEditor({row, action: 'grade'})}>
              {row.grade}{row.grade_is_override ? ' *' : ''}
            </Button> : row.grade}</td>
            {settings.canEdit && <td><Button
              aria-label={`Edit comment for ${row.username}`} onClick={() => openEditor({row, action: 'comment'})}>
              {plainComment(row.comment) || 'Add comment'}
            </Button></td>}
            {columns.slice(settings.canEdit ? 4 : 3).map(column => {
              const task = column.task;
              const score = task ? row.scores[task.name] : groupTotal(row, groups[column.label]);
              return <td key={column.field}>{task && settings.canEdit
                ? <Button aria-label={`Edit score ${task.name} for ${row.username}`}
                  onClick={() => openEditor({row, action: 'score', task: task.name})}>{score ?? '—'}</Button>
                : (score ?? '—')}</td>;
            })}
          </tr>)}</tbody>
        </table>
      </div>
      <div className="grades-controls">
        <Button disabled={page === 0} onClick={() => setPage(current => current - 1)}>Previous page</Button>
        <Button disabled={page + 1 >= pageCount} onClick={() => setPage(current => current + 1)}>Next page</Button>
      </div>
      <dialog ref={dialog} aria-labelledby="gravity-editor-title"
        onCancel={event => {if (pending) event.preventDefault();}} onClose={() => setEditor(undefined)}>
        {editor && <form onSubmit={save}>
          <h3 id="gravity-editor-title">{editor.action === 'score' ? `Edit score for ${editor.task}` : `Edit ${editor.action}`}</h3>
          <p>{editor.row.username}</p>
          {editor.action === 'comment'
            ? <label htmlFor="gradebook-comment">Comment
              <TextArea id="gradebook-comment" autoFocus controlProps={{maxLength: 1000}} value={value} onUpdate={setValue}/>
            </label>
            : <>
              <label htmlFor="gradebook-score">{editor.action === 'grade' ? 'Grade' : 'Score'}
                <input id="gradebook-score" required type="number" step={1} autoFocus value={value}
                  onChange={event => setValue(event.target.value)} />
              </label>
              {editor.action === 'score' && <label>
                <input type="checkbox" checked={solved} onChange={event => setSolved(event.target.checked)}/> Is solved
              </label>}
            </>}
          {error && <p role="alert">{error}</p>}
          <div className="grades-controls">
            <Button type="submit" view="action" disabled={pending}>Save</Button>
            {editor.action === 'grade' && editor.row.grade_is_override && <button
              type="submit" value="clear" formNoValidate disabled={pending}>Clear override</button>}
            <Button type="button" disabled={pending} onClick={() => dialog.current?.close()}>Cancel</Button>
          </div>
        </form>}
      </dialog>
    </div>
  </ThemeProvider>;
}

const mount = document.getElementById('gravity-gradebook');
const payload = document.getElementById('gravity-gradebook-data')?.textContent;
if (mount && payload) {
  createRoot(mount).render(<Gradebook settings={JSON.parse(payload) as Settings}/>);
}
