// jest-dom adds custom jest matchers for asserting on DOM nodes.
// allows you to do things like:
// expect(element).toHaveTextContent(/react/i)
// learn more: https://github.com/testing-library/jest-dom
import '@testing-library/jest-dom';

jest.mock('axios', () => {
  const mockAxios = jest.fn();
  mockAxios.create = jest.fn(() => mockAxios);
  mockAxios.get = jest.fn();
  mockAxios.post = jest.fn();
  mockAxios.put = jest.fn();
  mockAxios.patch = jest.fn();
  mockAxios.delete = jest.fn();
  mockAxios.interceptors = {
    request: { use: jest.fn(), eject: jest.fn() },
    response: { use: jest.fn(), eject: jest.fn() },
  };
  mockAxios.defaults = {};
  return mockAxios;
});

// Monaco needs a real browser (workers, canvas measurements), so tests use a
// textarea with the same value/onChange contract as @monaco-editor/react.
jest.mock('@monaco-editor/react', () => {
  const React = require('react');
  const MockEditor = ({ value, onChange, path, language, options }) =>
    React.createElement('textarea', {
      'data-testid': 'monaco-editor',
      'data-path': path,
      'data-language': language,
      'aria-label': `Editor for ${path}`,
      readOnly: !!options?.readOnly,
      value: value ?? '',
      onChange: (e) => onChange && onChange(e.target.value),
    });
  return { __esModule: true, default: MockEditor, Editor: MockEditor, loader: { config: () => {} } };
});
jest.mock('./components/workspace/monacoSetup', () => ({ __esModule: true, default: {} }));

// Ant Design uses window.matchMedia for responsive grid — jsdom doesn't implement it.
// Uses plain functions (not jest.fn) so CRA's resetMocks:true doesn't clear the implementation.
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  configurable: true,
  value: (query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
});
