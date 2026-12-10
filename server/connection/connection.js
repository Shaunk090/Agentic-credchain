const dns = require('dns');
const mongoose=require('mongoose')
const conn=process.env.CONNECTION_STRING || ''

// Atlas "mongodb+srv://" URLs need a DNS SRV lookup, which some networks
// (phone hotspots, some ISPs) fail with "querySrv EBADRESP". Use public DNS
// for these lookups. Override with MONGO_DNS_SERVERS="ip1,ip2" in server/.env.
if (conn.startsWith('mongodb+srv://')) {
  dns.setServers((process.env.MONGO_DNS_SERVERS || '8.8.8.8,1.1.1.1').split(',').map(s => s.trim()));
}

// Use the "credchain" database unless the URL names one.
const urlHasDbName = /^mongodb(\+srv)?:\/\/[^/]+\/[^/?]+/.test(conn);
const options = urlHasDbName ? {} : { dbName: process.env.DB_NAME || 'credchain' };

// If the database can't be reached, keep the server running (admin login and
// other non-database routes still work) and say clearly what is wrong,
// instead of crashing the whole backend.
mongoose.connect(conn, options)
  .then(() => console.log(`Connected to MongoDB (database: ${mongoose.connection.name})`))
  .catch(err => {
    console.error(`\n*** Could not connect to MongoDB: ${err.message}`);
    console.error('*** Check CONNECTION_STRING in server/.env (and Network Access if you use MongoDB Atlas).');
    console.error('*** Sign-up, submissions and the admin request list will not work until the database is reachable.\n');
  });

module.exports=mongoose.connection;
