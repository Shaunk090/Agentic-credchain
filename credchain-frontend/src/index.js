import React from 'react';
import ReactDOM from 'react-dom/client';
import './index.css';
import App from './App';
import { Web3ReactProvider } from '@web3-react/core';
import { Web3Provider } from '@ethersproject/providers';
import { Auth0Provider } from '@auth0/auth0-react';

function getLibrary(provider) {
  return new Web3Provider(provider);
}

const root = ReactDOM.createRoot(document.getElementById('root'));
root.render(

  <Auth0Provider
    domain={process.env.REACT_APP_AUTH0_DOMAIN || "dev-v6bucnzaq1tggaj8.us.auth0.com"}
    clientId={process.env.REACT_APP_AUTH0_CLIENT_ID || "cZXUsbpYu4yyMOC0CFc76JxWIT1F9XLt"}
    authorizationParams={{
      redirect_uri: window.location.origin
    }}
    cacheLocation="localstorage"
    useRefreshTokens={true}
  >
  <Web3ReactProvider getLibrary={getLibrary}>
    <App />
  </Web3ReactProvider>
  </Auth0Provider>
);
