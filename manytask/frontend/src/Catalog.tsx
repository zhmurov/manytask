import {useEffect, useMemo, useState} from 'react';
import {Button, TextInput, ThemeProvider} from '@gravity-ui/uikit';

type Course = {
  name: string;
  status: string;
  url: string;
  namespace_slug: string;
  namespace_url: string;
  can_edit: boolean;
  edit_url: string;
};

export type CatalogData = {
  courses: Course[];
  statusOrder: string[];
  enrollUrl: string;
  lightLogo: string;
  darkLogo: string;
};

declare global {
  function searchTermVariants(term: string): string[];
  function matchesSearchVariants(value: string, variants: string[]): boolean;
}

const VIEW_KEY = 'manytask.coursesView';
const SORT_COLUMNS = {name: 'Name', namespace_slug: 'Namespace', status: 'Status'} as const;
type SortKey = keyof typeof SORT_COLUMNS;
const humanize = (status: string) => status.replaceAll('_', ' ');
const readTheme = () => document.documentElement.dataset.bsTheme === 'dark' ? 'dark' : 'light';

function readView() {
  try {
    return localStorage.getItem(VIEW_KEY) === 'table' ? 'table' : 'list';
  } catch {
    return 'list';
  }
}

function statusRank(order: string[], status: string) {
  const index = order.indexOf(status);
  return index < 0 ? order.length : index;
}

function CourseList({courses, empty}: {courses: Course[]; empty: string}) {
  if (!courses.length) return <p>{empty}</p>;
  return <ul className="catalog-list">
    {courses.map(course => <li key={course.url}>
      <a href={course.url}>{course.name}</a>
      <span className="catalog-status">{humanize(course.status)}</span>
    </li>)}
  </ul>;
}

export function Catalog({data, onReady}: {data: CatalogData; onReady: () => void}) {
  const [theme, setTheme] = useState(readTheme);
  const [view, setView] = useState(readView);
  const [completed, setCompleted] = useState(false);
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('');
  const [sortKey, setSortKey] = useState<SortKey>('name');
  const [descending, setDescending] = useState(false);
  const [courseName, setCourseName] = useState('');
  const canEdit = data.courses.some(course => course.can_edit);

  useEffect(() => {
    onReady();
    const observer = new MutationObserver(() => setTheme(readTheme()));
    observer.observe(document.documentElement, {attributes: true, attributeFilter: ['data-bs-theme']});
    return () => observer.disconnect();
  }, [onReady]);

  const rank = (value: string) => statusRank(data.statusOrder, value);
  const statuses = [...new Set(data.courses.map(course => course.status))].sort((a, b) => rank(a) - rank(b));
  const terms = useMemo(() => searchTermVariants(query), [query]);
  const filtered = data.courses
    .filter(course => (!status || course.status === status) &&
      (matchesSearchVariants(course.name, terms) || matchesSearchVariants(course.namespace_slug, terms)))
    .sort((a, b) => {
      if (sortKey === 'namespace_slug' && Boolean(a.namespace_slug) !== Boolean(b.namespace_slug)) {
        return a.namespace_slug ? -1 : 1;
      }
      const result = sortKey === 'status'
        ? rank(a.status) - rank(b.status)
        : a[sortKey].localeCompare(b[sortKey], undefined, {sensitivity: 'base'});
      return descending ? -result : result;
    });

  return <ThemeProvider theme={theme} scoped>
    <main className="catalog-pilot">
      <header className="catalog-header">
        <img src={theme === 'dark' ? data.darkLogo : data.lightLogo} alt="Manytask" width={310} height={29}/>
        <h1>List of courses</h1>
        <Button onClick={() => {
          const next = view === 'list' ? 'table' : 'list';
          setView(next);
          try { localStorage.setItem(VIEW_KEY, next); } catch { /* use the current component state */ }
        }}>{view === 'list' ? 'Table view' : 'List view'}</Button>
      </header>

      {view === 'list' ? <section aria-label="Course list">
        <Button aria-expanded={completed} aria-controls="catalog-completed" onClick={() => setCompleted(!completed)}>
          {completed ? 'Hide completed courses' : 'Show completed courses'}
        </Button>
        <div id="catalog-completed" hidden={!completed}>
          <CourseList courses={data.courses.filter(course => course.status === 'finished')} empty="No finished courses yet."/>
        </div>
        <CourseList courses={data.courses.filter(course => course.status !== 'finished')} empty="Unfortunately, there are no courses yet."/>
      </section> : <section aria-label="Course table">
        <div className="catalog-controls">
          <label htmlFor="catalog-search">Search courses
            <TextInput id="catalog-search" value={query} onUpdate={setQuery} placeholder="Search courses..."/>
          </label>
          <label htmlFor="catalog-status">Course status
            <select id="catalog-status" value={status} onChange={event => setStatus(event.target.value)}>
              <option value="">All statuses</option>
              {statuses.map(value => <option key={value} value={value}>{humanize(value)}</option>)}
            </select>
          </label>
          <Button onClick={() => {setQuery(''); setStatus('');}}>Clear</Button>
        </div>
        <div className="catalog-table" role="region" aria-label="Courses" tabIndex={0}>
          <table>
            <thead><tr>
              {(Object.keys(SORT_COLUMNS) as SortKey[]).map(key => (
                <th scope="col" key={key} aria-sort={sortKey === key ? (descending ? 'descending' : 'ascending') : undefined}>
                  <Button onClick={() => {
                    setDescending(sortKey === key && !descending);
                    setSortKey(key);
                  }}>{SORT_COLUMNS[key]}</Button>
                </th>
              ))}
              {canEdit && <th scope="col">Edit</th>}
            </tr></thead>
            <tbody>{filtered.map(course => <tr key={course.url}>
              <th scope="row"><a href={course.url}>{course.name}</a></th>
              <td>{course.namespace_url
                ? <a href={course.namespace_url}>{course.namespace_slug}</a>
                : (course.namespace_slug || '—')}</td>
              <td>{humanize(course.status)}</td>
              {canEdit && <td>
                {course.can_edit && <a href={course.edit_url}>Edit {course.name}</a>}
              </td>}
            </tr>)}</tbody>
          </table>
        </div>
        <p role="status">{filtered.length === 0 ? 'No matching courses.' : `${filtered.length} courses`}</p>
      </section>}

      <form className="catalog-controls" onSubmit={event => {
        event.preventDefault();
        const name = courseName.trim();
        if (name && name !== '.' && name !== '..') {
          window.location.assign(data.enrollUrl.replace('__course__', encodeURIComponent(name)));
        }
      }}>
        <label htmlFor="catalog-enroll">Register on new course
          <TextInput id="catalog-enroll" value={courseName} onUpdate={setCourseName}
            placeholder="Course title..." controlProps={{required: true}}/>
        </label>
        <Button type="submit" view="action">Go</Button>
      </form>
    </main>
  </ThemeProvider>;
}
