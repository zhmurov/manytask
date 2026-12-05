import {Component, type ReactNode} from 'react';
import {createRoot} from 'react-dom/client';
import '@gravity-ui/uikit/styles/styles.css';
import {Catalog, type CatalogData} from './Catalog';
import './catalog.css';
import lightLogo from './brand/manytask-full.svg';
import darkLogo from './brand/manytask-full-dark.svg';

class CatalogFallback extends Component<{children: ReactNode; onError: () => void}, {failed: boolean}> {
  state = {failed: false};

  static getDerivedStateFromError() {
    return {failed: true};
  }

  componentDidCatch() {
    this.props.onError();
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const mount = document.getElementById('gravity-catalog');
const legacy = document.getElementById('catalog-jinja');
const payload = document.getElementById('gravity-catalog-data')?.textContent;
if (mount && legacy && payload) {
  const data = {...JSON.parse(payload), lightLogo, darkLogo} as CatalogData;
  createRoot(mount).render(
    <CatalogFallback onError={() => {legacy.hidden = false; mount.hidden = true;}}>
      <Catalog data={data} onReady={() => {legacy.hidden = true; mount.hidden = false;}}/>
    </CatalogFallback>,
  );
}
